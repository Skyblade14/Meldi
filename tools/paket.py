#!/usr/bin/env python3
"""Windows-Installationspaket bauen und Releases vorbereiten (nur Standardbibliothek).

    python tools/paket.py setze-version 0.2.0-rc.1      Version in allen Manifesten setzen, Changelog abschließen
    python tools/paket.py pruefe-tag v0.2.0-rc.1        Tag, Manifeste und Changelog passen zusammen
    python tools/paket.py notizen v0.2.0-rc.1 DATEI     Release-Notizen aus CHANGELOG.md schreiben
    python tools/paket.py bauen [--ausgabe paket]       ZIP bauen, braucht ein aktuelles frontend/dist
    python tools/paket.py rauchtest ZIP                 Installieren, Update und Rückweg echt durchspielen (nur Windows)

Das Paket enthält App, fertiges Frontend, uv, lego (Zertifikat über deSEC) und Meldis eigenen Caddy. Den baut vorher
`python tools/caddy_bauen.py` nach deploy/bin/caddy.exe, er kommt nicht als Download. Python und die Bibliotheken lädt
der Installer auf dem ELW-Rechner, geprüft gegen die Hashes aus uv.lock.
"""

import argparse
import datetime
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib
import urllib.request
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# Wie bei Dependabot nur Versionen, die mindestens 7 Tage alt sind. Dependabot pflegt diese Einträge nicht.
PYTHON_VERSION = "3.12.15"  # die Windows-Rechner sollen exakt das bekommen, was der Rauchtest geprüft hat


@dataclass(frozen=True)
class Download:
    url: str
    sha256: str
    # Datei im ZIP-Archiv → Pfad im Paket. Leerer Schlüssel: Der Download ist selbst die Datei.
    inhalt: dict[str, str] = field(default_factory=dict)


WERKZEUGE = [
    Download(
        "https://github.com/go-acme/lego/releases/download/v5.7.0/lego_v5.7.0_windows_amd64.zip",
        "02b38d9cbdc11bead97f763d454b7c2f303fefaa0deea8a2857c594f66cba911",
        {"lego.exe": "deploy/bin/lego.exe", "LICENSE": "lizenzen/lego-LICENSE.txt"},
    ),
    Download(
        "https://github.com/astral-sh/uv/releases/download/0.13.6/uv-x86_64-pc-windows-msvc.zip",
        "a2a8820d5eea32f08ef467ef3b7f66883a9b076d5737a2fc2fbb5f458d1bb50f",
        {"uv.exe": "deploy/bin/uv.exe"},
    ),
    Download(
        "https://raw.githubusercontent.com/astral-sh/uv/0.13.6/LICENSE-MIT",
        "860e3d7a86b84e6a7012c7a635fc64df475cebc6cce34dfeb73a5982ec58176c",
        {"": "lizenzen/uv-LICENSE-MIT.txt"},
    ),
    Download(
        "https://raw.githubusercontent.com/astral-sh/uv/0.13.6/LICENSE-APACHE",
        "c71d239df91726fc519c6eb72d318ec65820627232b2f796219e87dcf35d0ab4",
        {"": "lizenzen/uv-LICENSE-APACHE.txt"},
    ),
]

# Gebauter Caddy (tools/caddy_bauen.py). Statt einer Prüfsumme wie bei WERKZEUGE stehen go.sum und `go mod verify` dafür ein.
CADDY = "deploy/bin/caddy.exe"
# Dazu die Lizenztexte aller eingebundenen Go-Module, vom selben Bau erzeugt. Im Paket neben denen der anderen Werkzeuge.
CADDY_LIZENZEN = "deploy/bin/caddy-lizenzen-windows.txt"
CADDY_LIZENZEN_IM_PAKET = "lizenzen/caddy-lizenzen.txt"

# Positivliste: Was hier nicht steht, kann nicht ins öffentliche Paket geraten.
VERSIONIERT = (
    "LICENSE", "backend/alembic.ini", "backend/alembic/", "backend/app/", "backend/pyproject.toml", "backend/uv.lock",
    "deploy/Caddyfile", "deploy/Caddyfile.zertifikat", "deploy/installieren.ps1",
)
PFLICHT = (
    "VERSION", "LICENSE", "installieren.cmd", "backend/alembic.ini", "backend/app/main.py", "backend/uv.lock",
    "deploy/Caddyfile", "deploy/Caddyfile.zertifikat", "deploy/installieren.ps1", CADDY,
    "deploy/bin/lego.exe", "deploy/bin/uv.exe", "frontend/dist/index.html", CADDY_LIZENZEN_IM_PAKET,
)
VERBOTENE_ENDUNGEN = {
    ".db", ".db-wal", ".db-shm", ".sqlite", ".sqlite3", ".pem", ".key", ".crt", ".csr", ".p12", ".pfx", ".pyc",
    ".wav", ".webm", ".ogg", ".opus", ".mp3", ".m4a", ".mp4", ".flac", ".jpg", ".jpeg", ".heic",
}
VERBOTENE_ORDNER = {"data", "tests", "node_modules", ".venv", "__pycache__", ".git", "test-results"}

VERSION_MUSTER = re.compile(r"\d+\.\d+\.\d+(-rc\.\d+)?")
UNVEROEFFENTLICHT = "## Unveröffentlicht"

# Entfernen, sobald die Bedingungen für den ersten echten Einsatz (ROADMAP.md) erfüllt sind.
WARNUNG = """> **Achtung:** Meldi hat noch keine Zugangsprüfung. Jedes Gerät im WLAN oder VPN kann alle Nachrichten, Aufnahmen und
> Fotos lesen. Diese Version ist nur für Tests und Übungen ohne echte Einsatzdaten gedacht."""
# Dummy für den Rauchtest. Der Name ist der Platzhalter aus der Dokumentation, der Token gilt nirgends.
RAUCHTEST_ZERTIFIKAT = {"namen": ["meldi.beispiel.dedyn.io"], "desec_token": "rauchtest-token"}
INSTALLATION = """## Installation

ZIP herunterladen, entpacken und `installieren.cmd` starten. Details stehen in `docs/betrieb.md`."""


def pep440(version: str) -> str:
    """So schreibt uv die Version in uv.lock: aus 0.2.0-rc.1 wird 0.2.0rc1."""
    return version.replace("-rc.", "rc")


def lies_version(wurzel: Path = ROOT) -> str:
    return tomllib.loads((wurzel / "backend" / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]


def changelog_abschnitt(text: str, titel: str) -> str | None:
    """Inhalt unter der Überschrift „## titel …“, oder None, wenn es sie nicht gibt."""
    treffer = re.search(rf"^## {re.escape(titel)}(?: .*)?$", text, re.MULTILINE)
    if treffer is None:
        return None
    folgende = re.search(r"^## ", text[treffer.end():], re.MULTILINE)
    ende = treffer.end() + folgende.start() if folgende else len(text)
    return text[treffer.end():ende].strip()


def pruefe_tag(tag: str, wurzel: Path = ROOT) -> list[str]:
    if not tag.startswith("v") or not VERSION_MUSTER.fullmatch(tag[1:]):
        return [f"{tag}: erwartet wird vX.Y.Z oder vX.Y.Z-rc.N"]
    version = tag[1:]
    fehler = []
    if lies_version(wurzel) != version:
        fehler.append(f"backend/pyproject.toml: Version ist {lies_version(wurzel)}, Tag ist {version}")

    paket = json.loads((wurzel / "frontend" / "package.json").read_text(encoding="utf-8"))
    lock = json.loads((wurzel / "frontend" / "package-lock.json").read_text(encoding="utf-8"))
    for name, gefunden in (
        ("frontend/package.json", paket["version"]),
        ("frontend/package-lock.json", lock["version"]),
        ("frontend/package-lock.json (packages)", lock["packages"][""]["version"]),
    ):
        if gefunden != version:
            fehler.append(f"{name}: Version ist {gefunden}, Tag ist {version}")

    uv_lock = (wurzel / "backend" / "uv.lock").read_text(encoding="utf-8")
    eintrag = re.search(r'^name = "meldi"\nversion = "([^"]*)"', uv_lock, re.MULTILINE)
    if eintrag is None or eintrag.group(1) != pep440(version):
        fehler.append(f"backend/uv.lock: passt nicht zu {pep440(version)}, `uv lock` ausführen")

    changelog = (wurzel / "CHANGELOG.md").read_text(encoding="utf-8")
    if not changelog_abschnitt(changelog, version):
        fehler.append(f"CHANGELOG.md: kein Abschnitt oder kein Inhalt für {version}")
    return fehler


def release_notizen(tag: str, wurzel: Path = ROOT) -> str:
    changelog = (wurzel / "CHANGELOG.md").read_text(encoding="utf-8")
    abschnitt = changelog_abschnitt(changelog, tag[1:])
    if not abschnitt:
        raise SystemExit(f"CHANGELOG.md: kein Inhalt für {tag[1:]}")
    return f"{WARNUNG}\n\n{abschnitt}\n\n{INSTALLATION}\n"


def schliesse_changelog(text: str, version: str, datum: str) -> str:
    inhalt = changelog_abschnitt(text, "Unveröffentlicht")
    if inhalt is None:
        raise SystemExit(f"CHANGELOG.md: Überschrift „{UNVEROEFFENTLICHT}“ fehlt")
    if not inhalt:
        # Ein Kandidat wird unverändert zur stabilen Version, dann gibt es nichts Neues zu notieren.
        if "-rc." in version or not re.search(rf"^## {re.escape(version)}-rc\.\d+", text, re.MULTILINE):
            raise SystemExit("CHANGELOG.md: Der Abschnitt „Unveröffentlicht“ ist leer")
        inhalt = "Keine Änderungen seit dem letzten Release-Kandidaten."
    kopf = text[:text.index(UNVEROEFFENTLICHT)]
    rest_start = text.index(UNVEROEFFENTLICHT) + len(UNVEROEFFENTLICHT)
    folgende = re.search(r"^## ", text[rest_start:], re.MULTILINE)
    rest = text[rest_start + folgende.start():] if folgende else ""
    return f"{kopf}{UNVEROEFFENTLICHT}\n\n## {version} ({datum})\n\n{inhalt}\n" + (f"\n{rest}" if rest else "")


def setze_version(version: str, wurzel: Path = ROOT) -> None:
    if not VERSION_MUSTER.fullmatch(version):
        raise SystemExit(f"{version}: erwartet wird X.Y.Z oder X.Y.Z-rc.N")

    changelog = wurzel / "CHANGELOG.md"
    neu = schliesse_changelog(changelog.read_text(encoding="utf-8"), version, datetime.date.today().isoformat())

    pyproject = wurzel / "backend" / "pyproject.toml"
    text, anzahl = re.subn(
        r'^version = "[^"]*"', f'version = "{version}"', pyproject.read_text(encoding="utf-8"), count=1, flags=re.MULTILINE
    )
    if anzahl != 1:
        raise SystemExit("backend/pyproject.toml: keine Version gefunden")
    pyproject.write_text(text, encoding="utf-8")
    changelog.write_text(neu, encoding="utf-8")

    for name in ("package.json", "package-lock.json"):
        datei = wurzel / "frontend" / name
        daten = json.loads(datei.read_text(encoding="utf-8"))
        daten["version"] = version
        if "packages" in daten:
            daten["packages"][""]["version"] = version
        datei.write_text(json.dumps(daten, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def pruefe_paketnamen(namen: list[str]) -> list[str]:
    """Letzte Sperre vor der Veröffentlichung. Namen ohne den Ordner meldi-<version>/ am Anfang."""
    fehler = []
    for name in namen:
        pfad = Path(name)
        if pfad.name == ".env" or pfad.name.startswith(".env.") or pfad.suffix.lower() in VERBOTENE_ENDUNGEN:
            fehler.append(f"{name}: darf nicht ins Paket")
        elif VERBOTENE_ORDNER.intersection(pfad.parts):
            fehler.append(f"{name}: Ordner darf nicht ins Paket")
    fehler.extend(f"{name}: fehlt im Paket" for name in PFLICHT if name not in namen)
    return fehler


def lade(download: Download, cache: Path) -> Path:
    cache.mkdir(parents=True, exist_ok=True)
    datei = cache / f"{download.sha256[:16]}-{download.url.rsplit('/', 1)[1]}"
    if not datei.is_file():
        print(f"Lade {download.url}", flush=True)
        with urllib.request.urlopen(download.url, timeout=120) as antwort:
            datei.write_bytes(antwort.read())
    if hashlib.sha256(datei.read_bytes()).hexdigest() != download.sha256:
        datei.unlink()
        raise SystemExit(f"Falsche Prüfsumme: {download.url}")
    return datei


def versionierte_dateien(wurzel: Path) -> list[str]:
    ausgabe = subprocess.run(["git", "ls-files", "-z"], cwd=wurzel, check=True, capture_output=True).stdout
    alle = [name for name in ausgabe.decode("utf-8").split("\0") if name]
    return [n for n in alle if any(n == v or (v.endswith("/") and n.startswith(v)) for v in VERSIONIERT)]


def bauen(ausgabe: Path, wurzel: Path = ROOT, cache: Path | None = None) -> Path:
    dist = wurzel / "frontend" / "dist"
    if not (dist / "index.html").is_file():
        raise SystemExit("frontend/dist fehlt, zuerst `npm run build` in frontend/ ausführen")

    for name in (CADDY, CADDY_LIZENZEN):
        if not (wurzel / name).is_file():
            raise SystemExit(f"{name} fehlt, zuerst `python tools/caddy_bauen.py --ziel windows` ausführen (braucht Go)")

    version = lies_version(wurzel)
    wurzelname = f"meldi-{version}"
    ausgabe.mkdir(parents=True, exist_ok=True)
    ziel = ausgabe / f"{wurzelname}-windows-x64.zip"
    cache = cache or ausgabe / ".cache"

    namen: list[str] = []
    with zipfile.ZipFile(ziel, "w", zipfile.ZIP_DEFLATED) as paket:
        def schreibe(name: str, daten: bytes) -> None:
            namen.append(name)
            paket.writestr(f"{wurzelname}/{name}", daten)

        for name in versionierte_dateien(wurzel):
            schreibe(name, (wurzel / name).read_bytes())
        for datei in sorted(p for p in dist.rglob("*") if p.is_file()):
            schreibe(f"frontend/dist/{datei.relative_to(dist).as_posix()}", datei.read_bytes())
        schreibe(CADDY, (wurzel / CADDY).read_bytes())
        schreibe(CADDY_LIZENZEN_IM_PAKET, (wurzel / CADDY_LIZENZEN).read_bytes())

        schreibe("VERSION", f"{version}\n".encode())
        schreibe("backend/.python-version", f"{PYTHON_VERSION}\n".encode())
        # cmd.exe braucht CRLF, sonst verrutschen Sprungmarken. Im Repository steht die Datei mit LF.
        cmd = (wurzel / "deploy" / "installieren.cmd").read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
        schreibe("installieren.cmd", cmd)

        for download in WERKZEUGE:
            datei = lade(download, cache)
            if "" in download.inhalt:
                schreibe(download.inhalt[""], datei.read_bytes())
                continue
            with zipfile.ZipFile(datei) as archiv:
                for mitglied, name in download.inhalt.items():
                    schreibe(name, archiv.read(mitglied))

    if fehler := pruefe_paketnamen(namen):
        ziel.unlink()
        raise SystemExit("\n".join(fehler))
    print(f"{ziel} ({ziel.stat().st_size / 1024 / 1024:.0f} MB, {len(namen)} Dateien)")
    return ziel


def _soll(bedingung: object, text: str) -> None:
    if not bedingung:
        raise SystemExit(f"Rauchtest fehlgeschlagen: {text}")


def _installiere(quelle: Path, ziel: Path, *argumente: str) -> None:
    # /s mit äußerem Anführungszeichenpaar: Sonst zerlegt cmd.exe Pfade mit Leerzeichen.
    zusatz = " ".join(argumente)
    befehl = f'cmd.exe /d /s /c ""{quelle / "installieren.cmd"}" -Ziel "{ziel}" -Still -OhneModell {zusatz}"'
    umgebung = {k: v for k, v in os.environ.items() if k not in {"VIRTUAL_ENV", "UV_PYTHON"}}
    ergebnis = subprocess.run(befehl, env=umgebung)
    _soll(ergebnis.returncode == 0, f"Installer endete mit Code {ergebnis.returncode}")


def caddy_pruefumgebung(
    caddy_dir: Path, basis: dict[str, str] | None = None, zertifikat: tuple[Path, Path] | None = None
) -> dict[str, str]:
    """Die Variablen, die das Startfenster Caddy mitgibt (`prozesse.caddy_umgebung`). Ohne `MELDI_CADDY_DIR` bricht Caddy
    schon beim Lesen des Caddyfiles ab (`storage file_system` ohne Pfad). Mit `zertifikat` (Zertifikat, Schlüssel) auch
    die Variablen für `Caddyfile.zertifikat`. Hier ohne Import der App, nur Standardbibliothek."""
    umgebung = dict(os.environ if basis is None else basis)
    umgebung["MELDI_HOST"] = "192.168.8.10"
    umgebung["MELDI_CADDY_DIR"] = caddy_dir.as_posix()
    if zertifikat is not None:
        umgebung["MELDI_TLS_CERT"] = zertifikat[0].as_posix()
        umgebung["MELDI_TLS_KEY"] = zertifikat[1].as_posix()
    return umgebung


def _pruefe_laufende_app(ziel: Path) -> None:
    backend = ziel / "aktiv" / "backend"
    python = backend / ".venv" / "Scripts" / "python.exe"
    module = "tkinter, customtkinter, av, faster_whisper, ctranslate2, app.main, app.starter.fenster"
    subprocess.run([str(python), "-c", f"import {module}"], cwd=backend, check=True)
    entwicklung = subprocess.run([str(python), "-c", "import pytest"], cwd=backend, capture_output=True)
    _soll(entwicklung.returncode != 0, "Entwicklungspakete sind mitinstalliert")

    deploy = ziel / "aktiv" / "deploy"
    caddy = [str(deploy / "bin" / "caddy.exe"), "validate", "--adapter", "caddyfile"]
    subprocess.run(
        [*caddy, "--config", str(deploy / "Caddyfile")], env=caddy_pruefumgebung(ziel / "data" / "caddy"), check=True
    )
    _pruefe_zertifikat_betrieb(ziel)

    port = 8765
    umgebung = {**os.environ, "MELDI_STT_ENABLED": "false", "MELDI_COOKIE_SECURE": "false"}
    server = subprocess.Popen(
        [str(python), "-m", "uvicorn", "--factory", "app.main:create_app", "--host", "127.0.0.1", "--port", str(port)],
        cwd=backend, env=umgebung,
    )
    ohne_proxy = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        gesundheit = None
        frist = time.monotonic() + 120
        while time.monotonic() < frist and gesundheit is None:
            _soll(server.poll() is None, "Server ist abgestürzt")
            try:
                with ohne_proxy.open(f"http://127.0.0.1:{port}/api/health", timeout=2) as antwort:
                    gesundheit = json.loads(antwort.read())
            except OSError:
                time.sleep(1)
        _soll(gesundheit and gesundheit.get("ok"), "/api/health antwortet nicht")
        with ohne_proxy.open(f"http://127.0.0.1:{port}/", timeout=5) as antwort:
            _soll(b"/assets/" in antwort.read(), "Startseite enthält das Frontend nicht")
    finally:
        server.terminate()
        server.wait(30)
    _soll((ziel / "data" / "meldi.db").is_file(), "Die Datenbank liegt nicht im Datenordner")


# Läuft im installierten Python. Ohne Netz: Mit einem brauchbaren Zertifikat startet das Startfenster lego gar nicht.
_ZERTIFIKAT_PRUEFUNG = """
import json, subprocess, sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from app.starter import prozesse, zertifikat
from app.starter.ordner import Startauftrag

data = Path(sys.argv[1])
einstellungen = zertifikat.lade_einstellungen(data)
name = einstellungen.host
kommando = zertifikat.lego_kommando(einstellungen, data, [sys.argv[2]])
assert not any("rauchtest-token" in teil for teil in kommando) and ["--domains", name] == kommando[kommando.index("--domains"):][:2], kommando

crt, key = zertifikat.zertifikat_pfade(data)
crt.parent.mkdir(parents=True, exist_ok=True)
schluessel = ec.generate_private_key(ec.SECP256R1())
inhaber = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
jetzt = datetime.now(UTC)
selbst = (
    x509.CertificateBuilder().subject_name(inhaber).issuer_name(inhaber).public_key(schluessel.public_key())
    .serial_number(x509.random_serial_number()).not_valid_before(jetzt - timedelta(hours=1))
    .not_valid_after(jetzt + timedelta(days=60))
    .add_extension(x509.SubjectAlternativeName([x509.DNSName(name)]), critical=False)
    .sign(schluessel, hashes.SHA256())
)
crt.write_bytes(selbst.public_bytes(serialization.Encoding.PEM))
key.write_bytes(schluessel.private_bytes(
    serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
))

dienste = prozesse.dienste_fuer(data, Startauftrag("r" * 32, "Rauchtest", data / "ablage"), lego=[sys.argv[2]])
assert dienste.zertifikat.aktiv and dienste.host == name, dienste.zertifikat.anzeige()
assert not dienste.erneuerung_noetig() and not (data / "logs" / "lego.log").exists()
assert dienste.caddy.befehl.kommando[-1] == str(prozesse.CADDYFILE_ZERTIFIKAT), dienste.caddy.befehl.kommando
for umgebung in (dienste.server.befehl.umgebung, dienste.caddy.befehl.umgebung):
    assert "DESEC_TOKEN" not in umgebung
assert dienste.server.befehl.umgebung["MELDI_ADRESSE"] == "https://" + name
# Caddy mit genau der Datei und Umgebung, die auch das Startfenster nimmt
validieren = [dienste.caddy.befehl.kommando[0], "validate", *dienste.caddy.befehl.kommando[2:]]
subprocess.run(validieren, env=dienste.caddy.befehl.umgebung, check=True)
print("Zertifikat-Betrieb bestanden")
"""


def _pruefe_zertifikat_betrieb(ziel: Path) -> None:
    lego = ziel / "aktiv" / "deploy" / "bin" / "lego.exe"
    version = subprocess.run([str(lego), "--version"], capture_output=True, text=True, check=True)
    _soll("lego version" in version.stdout, "lego.exe meldet keine Version")
    backend = ziel / "aktiv" / "backend"
    python = backend / ".venv" / "Scripts" / "python.exe"
    subprocess.run([str(python), "-c", _ZERTIFIKAT_PRUEFUNG, str(ziel / "data"), str(lego)], cwd=backend, check=True)


def rauchtest(zip_datei: Path) -> None:
    """Prüft das ausgelieferte Paket: Erstinstallation, Update mit Sicherung, Serverstart, Rückweg."""
    if os.name != "nt":
        raise SystemExit("Der Rauchtest läuft nur unter Windows")

    # Kurzer Pfad wegen MAX_PATH, Leerzeichen und Umlaut decken die Quoting-Fehler auf.
    basis = Path(tempfile.mkdtemp(prefix="mä l", dir=os.environ.get("RUNNER_TEMP") or None))
    with zipfile.ZipFile(zip_datei) as paket:
        paket.extractall(basis / "q")
    neu = next((basis / "q").iterdir())
    version = (neu / "VERSION").read_text(encoding="utf-8").strip()
    ziel = basis / "z"

    # Eine „ältere Version“ mit kürzerer Migrationskette, damit der Rückweg die Datenbank zurückspielen muss.
    alt_version = "0.0.1-rauchtest"
    alt = basis / "a" / f"meldi-{alt_version}"
    shutil.copytree(neu, alt)
    (alt / "VERSION").write_text(f"{alt_version}\n", encoding="utf-8")
    sorted((alt / "backend" / "alembic" / "versions").glob("*.py"))[-1].unlink()

    print("\n=== Erstinstallation ===", flush=True)
    _installiere(alt, ziel)
    def aktive() -> str:
        return (ziel / "aktiv" / "VERSION").read_text(encoding="utf-8").strip()

    _soll(aktive() == alt_version, "Die erste Version ist nicht aktiv")

    einsatz = ziel / "data" / "einsaetze" / "rauchtest"
    (einsatz / "vorlaeufig").mkdir(parents=True)
    (einsatz / "meldi.db").write_bytes(b"alt")
    (einsatz / "vorlaeufig" / "nie-abgesendet.bin").write_bytes(b"x")
    einstellungen = ziel / "data" / "zertifikat.json"
    einstellungen.write_text(json.dumps(RAUCHTEST_ZERTIFIKAT), encoding="utf-8")

    print("\n=== Update ===", flush=True)
    _installiere(neu, ziel)
    _soll(aktive() == version, "Die neue Version ist nicht aktiv")
    sicherung = ziel / "data" / "sicherung" / alt_version / "einsaetze" / "rauchtest"
    _soll((sicherung / "meldi.db").read_bytes() == b"alt", "Die Datenbank wurde nicht gesichert")
    _soll(not (sicherung / "vorlaeufig").exists(), "Vorläufige Uploads gehören nicht in die Sicherung")
    _soll(json.loads(einstellungen.read_text(encoding="utf-8")) == RAUCHTEST_ZERTIFIKAT, "zertifikat.json ist weg")

    print("\n=== Serverstart ===", flush=True)
    _pruefe_laufende_app(ziel)

    print("\n=== Rückweg ===", flush=True)
    (einsatz / "meldi.db").write_bytes(b"neu")
    _installiere(neu, ziel, "-Zurueck")
    _soll(aktive() == alt_version, "Der Rückweg hat die Version nicht umgestellt")
    _soll((einsatz / "meldi.db").read_bytes() == b"alt", "Der Rückweg hat die Datenbank nicht zurückgespielt")
    aufgehoben = list((ziel / "data" / "sicherung").glob("vor-rueckweg-*/rauchtest/meldi.db"))
    _soll(aufgehoben and aufgehoben[0].read_bytes() == b"neu", "Der neuere Stand wurde nicht aufgehoben")
    print("\nRauchtest bestanden")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    befehle = parser.add_subparsers(dest="befehl", required=True)
    befehle.add_parser("setze-version").add_argument("version")
    befehle.add_parser("pruefe-tag").add_argument("tag")
    notizen = befehle.add_parser("notizen")
    notizen.add_argument("tag")
    notizen.add_argument("datei", type=Path)
    befehle.add_parser("bauen").add_argument("--ausgabe", type=Path, default=ROOT / "paket")
    befehle.add_parser("rauchtest").add_argument("zip", type=Path)
    args = parser.parse_args()

    if args.befehl == "setze-version":
        setze_version(args.version)
        uv = shutil.which("uv")
        if uv is None:
            raise SystemExit("uv nicht gefunden, `uv lock` in backend/ von Hand ausführen")
        subprocess.run([uv, "lock"], cwd=ROOT / "backend", check=True)
    elif args.befehl == "pruefe-tag":
        fehler = pruefe_tag(args.tag)
        for eintrag in fehler:
            print(eintrag, file=sys.stderr)
        return 1 if fehler else 0
    elif args.befehl == "notizen":
        args.datei.write_text(release_notizen(args.tag), encoding="utf-8")
    elif args.befehl == "bauen":
        bauen(args.ausgabe)
    elif args.befehl == "rauchtest":
        rauchtest(args.zip)
    return 0


if __name__ == "__main__":
    sys.exit(main())
