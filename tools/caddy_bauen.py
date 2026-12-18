#!/usr/bin/env python3
"""Meldis eigenen Caddy bauen: das offizielle Caddy mit dem deSEC-Modul (nur Standardbibliothek, braucht Go).

    python tools/caddy_bauen.py [--ziel windows|linux] [--ausgabe PFAD] [--validiere]

Quelle ist das Go-Modul `deploy/caddy/` (Versionen in go.mod, Prüfsummen in go.sum). Ausgabe ist `deploy/bin/caddy.exe`
(Windows, das nimmt `paket.py bauen` ins Paket) bzw. `deploy/bin/caddy` (Linux, das findet das Startfenster vor dem
`caddy` im PATH). Daneben liegt `caddy-lizenzen-<system>.txt` mit den Lizenztexten aller eingebundenen Go-Module und
von Go selbst (die Lizenzen verlangen sie bei der Weitergabe des Programms). Fehlt einem Modul die Lizenzdatei, bricht
der Bau ab. Danach wird geprüft, dass das deSEC-Modul im Programm steckt. Mit `--validiere` prüft es zusätzlich
beide Caddyfiles mit der Umgebung des Startfensters (nur, wenn sich das Programm hier ausführen lässt).

Go wird nie nachgeladen (`GOTOOLCHAIN=local`): Eine Toolchain, die der Build still aus dem Netz holt, wäre ein
zusätzlicher unbemerkter Bezug. In CI liefert `setup-go` das neueste Go der Linie aus den Workflows, lokal muss `go`
mindestens so neu sein wie die go-Zeile in go.mod. Ist es älter, bricht Go mit einer klaren Meldung ab.
"""

import argparse
import os
import platform
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))  # für `import paket`, auch wenn ein Test uns lädt

from paket import caddy_pruefumgebung  # noqa: E402

GO_MODUL = ROOT / "deploy" / "caddy"
AUSGABE_ORDNER = ROOT / "deploy" / "bin"
CADDYFILES = ("Caddyfile", "Caddyfile.zertifikat")
MODUL = "dns.providers.desec"
GO_PAKET = "github.com/caddy-dns/desec"
LIZENZ_DATEIEN = ("LICENSE", "LICENCE", "COPYING", "NOTICE")  # Anfang des Dateinamens, Groß-/Kleinschreibung egal


@dataclass(frozen=True)
class Ziel:
    goos: str
    goarch: str
    datei: str


ZIELE = {
    "windows": Ziel("windows", "amd64", "caddy.exe"),
    "linux": Ziel("linux", "amd64", "caddy"),
}


def go_umgebung(ziel: Ziel, basis: dict[str, str] | None = None) -> dict[str, str]:
    umgebung = dict(os.environ if basis is None else basis)
    umgebung.update(
        CGO_ENABLED="0",  # statisch gelinkt, kein C-Compiler nötig, gleiches Ergebnis auf jedem Rechner
        GOOS=ziel.goos,
        GOARCH=ziel.goarch,
        GOFLAGS="-mod=readonly",  # der Build ändert nie still go.mod oder go.sum
        GOTOOLCHAIN="local",
        GOWORK="off",
    )
    return umgebung


def bau_kommando(go: str, ausgabe: Path) -> list[str]:
    return [go, "build", "-trimpath", "-ldflags", "-s -w", "-o", str(ausgabe), "."]


def finde_go() -> str:
    go = shutil.which("go")
    if go is None:
        raise SystemExit(
            "Go nicht gefunden. Installieren (https://go.dev/dl/, Version siehe deploy/caddy/go.mod) "
            "und in den PATH aufnehmen."
        )
    return go


@dataclass(frozen=True)
class Modul:
    pfad: str
    version: str
    ordner: Path


def lizenz_ausgabe(ausgabe: Path, ziel: Ziel) -> Path:
    # Je Ziel eine Datei: Ein Bau für Linux soll die Liste für das Windows-Paket nie überschreiben.
    return ausgabe.parent / f"caddy-lizenzen-{ziel.goos}.txt"


def parse_module(ausgabe_von_go_list: str) -> list[Modul]:
    """Zeilen `pfad<TAB>version<TAB>ordner` von `go list -deps`, doppelte und leere Zeilen fallen weg."""
    module = {}
    for zeile in ausgabe_von_go_list.splitlines():
        teile = zeile.rstrip("\r").split("\t")
        if len(teile) == 3 and teile[0]:
            module[(teile[0], teile[1])] = Modul(teile[0], teile[1], Path(teile[2]))
    return [module[k] for k in sorted(module)]


def lizenzdateien(ordner: Path) -> list[Path]:
    if not ordner.is_dir():
        return []
    # Nach dem Namen sortieren: Pfade vergleicht Windows ohne Groß-/Kleinschreibung, die Reihenfolge wäre je System anders.
    return sorted(
        (d for d in ordner.iterdir() if d.is_file() and d.name.upper().startswith(LIZENZ_DATEIEN)), key=lambda d: d.name
    )


def sammle_lizenzen(module: list[Modul], go_lizenz: Path) -> str:
    """Ein Text mit allen Lizenzen, je Modul unter Pfad und Version. Zuerst Go selbst (die Standardbibliothek steckt im
    Programm). Ein Modul ohne Lizenzdatei bricht ab: Weitergeben dürfte man es dann nicht."""
    ohne = [f"{m.pfad} {m.version}" for m in module if not lizenzdateien(m.ordner)]
    if ohne or not go_lizenz.is_file():
        fehlend = ohne + ([] if go_lizenz.is_file() else [f"Go ({go_lizenz})"])
        raise SystemExit("Keine Lizenzdatei gefunden für:\n  " + "\n  ".join(fehlend))
    abschnitte = [("Go (Standardbibliothek)", go_lizenz)]
    abschnitte += [(f"{m.pfad} {m.version}", d) for m in module for d in lizenzdateien(m.ordner)]
    return "".join(
        f"{'=' * 78}\n{titel} - {datei.name}\n{'=' * 78}\n\n{datei.read_text(encoding='utf-8', errors='replace').strip()}\n\n"
        for titel, datei in abschnitte
    )


def schreibe_lizenzen(go: str, ziel: Ziel, ausgabe: Path) -> Path:
    """Alle Module, die wirklich ins Programm für dieses Ziel gelinkt sind (nicht nur die aus go.mod)."""
    umgebung = go_umgebung(ziel)
    vorlage = "{{with .Module}}{{if not .Main}}{{.Path}}\t{{.Version}}\t{{.Dir}}{{end}}{{end}}"
    liste = subprocess.run(
        [go, "list", "-deps", "-f", vorlage, "."], cwd=GO_MODUL, env=umgebung, capture_output=True, text=True
    )
    wurzel = subprocess.run([go, "env", "GOROOT"], cwd=GO_MODUL, env=umgebung, capture_output=True, text=True)
    if liste.returncode != 0 or wurzel.returncode != 0 or not wurzel.stdout.strip():
        raise SystemExit(f"Lizenzen: go list schlägt fehl. {liste.stderr.strip()} {wurzel.stderr.strip()}".strip())
    module = parse_module(liste.stdout)
    if not module:
        raise SystemExit("Lizenzen: go list nennt keine Module")
    ziel_datei = lizenz_ausgabe(ausgabe, ziel)
    ziel_datei.write_text(sammle_lizenzen(module, Path(wurzel.stdout.strip()) / "LICENSE"), encoding="utf-8")
    print(f"{ziel_datei.name}: {len(module)} Module + Go, {ziel_datei.stat().st_size // 1024} KB")
    return ziel_datei


def laeuft_hier(ziel: Ziel) -> bool:
    """Ob sich das gebaute Programm auf diesem Rechner ausführen lässt."""
    system = "windows" if os.name == "nt" else sys.platform.removesuffix("2")
    return system == ziel.goos and platform.machine().lower() in {"x86_64", "amd64"} and ziel.goarch == "amd64"


def baue(go: str, ziel: Ziel, ausgabe: Path) -> None:
    ausgabe.parent.mkdir(parents=True, exist_ok=True)
    ergebnis = subprocess.run(bau_kommando(go, ausgabe), cwd=GO_MODUL, env=go_umgebung(ziel))
    if ergebnis.returncode != 0:
        raise SystemExit(f"go build ist fehlgeschlagen (Code {ergebnis.returncode}), siehe Ausgabe oben.")


def enthaelt_modul(ausgabe_von_go_version: str) -> bool:
    """`go version -m` listet alle eingebundenen Module als `dep<TAB>pfad<TAB>version`."""
    for zeile in ausgabe_von_go_version.splitlines():
        teile = zeile.strip().split("\t")
        if len(teile) >= 3 and teile[0] == "dep" and teile[1] == GO_PAKET:
            return True
    return False


def pruefe_modul(go: str, ziel: Ziel, ausgabe: Path) -> None:
    """Das deSEC-Modul muss im Programm stecken. Ein fremdes Ziel lässt sich nicht ausführen, dann zeigt Go die
    eingebundenen Module aus dem Programm selbst."""
    info = subprocess.run([go, "version", "-m", str(ausgabe)], capture_output=True, text=True)
    if info.returncode != 0 or not enthaelt_modul(info.stdout):
        raise SystemExit(f"{ausgabe.name}: Modul {GO_PAKET} fehlt im Programm. {info.stderr.strip()}")
    if not laeuft_hier(ziel):
        print(f"{ausgabe.name}: {GO_PAKET} eingebunden (hier nicht ausführbar, geprüft mit `go version -m`)")
        return
    module = subprocess.run([str(ausgabe), "list-modules"], capture_output=True, text=True)
    if module.returncode != 0 or MODUL not in module.stdout.split():
        raise SystemExit(f"{ausgabe.name}: `caddy list-modules` nennt {MODUL} nicht. {module.stderr.strip()}")
    print(f"{ausgabe.name}: {MODUL} vorhanden")


def erzeuge_testzertifikat(ordner: Path, name: str) -> tuple[Path, Path]:
    """Wertloses Zertifikat, nur damit `caddy validate` die Zertifikatsdateien laden kann. Braucht openssl."""
    openssl = shutil.which("openssl")
    if openssl is None:
        raise SystemExit("openssl nicht gefunden, das Testzertifikat für die Prüfung der Caddyfiles fehlt")
    crt, key = ordner / "test.crt", ordner / "test.key"
    ergebnis = subprocess.run(
        [openssl, "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes", "-days", "1",
         "-subj", f"/CN={name}", "-keyout", str(key), "-out", str(crt)],
        capture_output=True, text=True,
    )
    if ergebnis.returncode != 0:
        raise SystemExit(f"openssl konnte das Testzertifikat nicht erzeugen (Code {ergebnis.returncode}):\n"
                         f"{ergebnis.stderr.strip()}")
    return crt, key


def validiere_caddyfiles(caddy: Path, deploy: Path = ROOT / "deploy") -> None:
    """Beide Caddyfiles mit der Umgebung, die das Startfenster Caddy mitgibt. Ohne Umgebung muss es scheitern,
    sonst prüfte der Aufruf nichts."""
    with tempfile.TemporaryDirectory(prefix="meldi-caddy-") as tmp:
        ordner = Path(tmp)
        crt, key = erzeuge_testzertifikat(ordner, "192.168.8.10")
        umgebung = caddy_pruefumgebung(ordner / "caddy", zertifikat=(crt, key))
        leer = {k: v for k, v in os.environ.items() if not k.startswith(("MELDI_", "DESEC_"))}
        for name in CADDYFILES:
            kommando = [str(caddy), "validate", "--adapter", "caddyfile", "--config", str(deploy / name)]
            ok = subprocess.run(kommando, env=umgebung, capture_output=True, text=True)
            if ok.returncode != 0:
                raise SystemExit(f"{name}: caddy validate schlägt fehl:\n{ok.stderr.strip()}")
            if subprocess.run(kommando, env=leer, capture_output=True).returncode == 0:
                raise SystemExit(f"{name}: validiert auch ohne die Umgebung des Startfensters, die Prüfung ist leer")
            print(f"{name}: gültig")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--ziel", choices=ZIELE, default="windows" if os.name == "nt" else "linux")
    parser.add_argument("--ausgabe", type=Path, help="Standard: deploy/bin/caddy.exe bzw. deploy/bin/caddy")
    parser.add_argument("--validiere", action="store_true", help="auch die Caddyfiles prüfen (nur wenn ausführbar)")
    args = parser.parse_args(argv)

    ziel = ZIELE[args.ziel]
    ausgabe = (args.ausgabe or AUSGABE_ORDNER / ziel.datei).resolve()
    if args.validiere and not laeuft_hier(ziel):
        raise SystemExit(f"--validiere: Das Programm für {args.ziel} lässt sich hier nicht ausführen")

    go = finde_go()
    # Eine alte Lizenzliste darf nie neben einem neuen Programm liegen bleiben, falls die Sammlung unten scheitert.
    lizenz_ausgabe(ausgabe, ziel).unlink(missing_ok=True)
    baue(go, ziel, ausgabe)
    pruefe_modul(go, ziel, ausgabe)
    schreibe_lizenzen(go, ziel, ausgabe)
    if args.validiere:
        validiere_caddyfiles(ausgabe)
    print(ausgabe)
    return 0


if __name__ == "__main__":
    sys.exit(main())
