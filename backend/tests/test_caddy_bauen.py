"""Bau von Meldis eigenem Caddy (`tools/caddy_bauen.py`). Die Tests brauchen weder Go noch Caddy: Der echte Bau läuft
im CI-Job `Caddy-Build`."""

import importlib.util
import re
import subprocess
import sys
from pathlib import Path

import pytest

from app.config import PROJECT_DIR

for name in ("paket", "caddy_bauen"):
    spec = importlib.util.spec_from_file_location(name, PROJECT_DIR / "tools" / f"{name}.py")
    modul = importlib.util.module_from_spec(spec)
    sys.modules[name] = modul  # dataclass sucht das Modul dort
    spec.loader.exec_module(modul)
cb = sys.modules["caddy_bauen"]

GO_VERSION_AUSGABE = (
    "caddy.exe: go1.26.12\n\tpath\tmeldi/caddy\n\tmod\tmeldi/caddy\t(devel)\n"
    "\tdep\tgithub.com/caddy-dns/desec\tv1.1.1\th1:abc=\n\tdep\tgithub.com/libdns/desec\tv1.1.1\th1:def=\n"
)


class Aufrufe:
    """Ersetzt subprocess.run und merkt sich die Aufrufe. `antwort` bekommt das Kommando."""

    def __init__(self, antwort):
        self.antwort = antwort
        self.aufrufe: list[tuple[list[str], dict]] = []

    def __call__(self, kommando, **kwargs):
        self.aufrufe.append((list(kommando), kwargs))
        code, aus, fehler = self.antwort(list(kommando), kwargs)
        return subprocess.CompletedProcess(kommando, code, aus, fehler)


def test_go_umgebung_ist_statisch_schreibgeschuetzt_und_ohne_nachladen():
    basis = {"PATH": "/x", "GOFLAGS": "-mod=mod", "GOTOOLCHAIN": "auto", "CGO_ENABLED": "1", "GOOS": "plan9"}
    umgebung = cb.go_umgebung(cb.ZIELE["windows"], basis)
    assert umgebung == {
        "PATH": "/x", "GOFLAGS": "-mod=readonly", "GOTOOLCHAIN": "local", "CGO_ENABLED": "0", "GOOS": "windows",
        "GOARCH": "amd64", "GOWORK": "off",
    }
    assert basis["GOOS"] == "plan9"  # Eingabe bleibt unverändert
    assert cb.go_umgebung(cb.ZIELE["linux"], {})["GOOS"] == "linux"


def test_ziele_und_dateinamen():
    assert {k: z.datei for k, z in cb.ZIELE.items()} == {"windows": "caddy.exe", "linux": "caddy"}
    assert all(z.goarch == "amd64" for z in cb.ZIELE.values())


def test_bau_kommando_ist_reproduzierbar_und_ohne_pfade_im_programm(tmp_path):
    kommando = cb.bau_kommando("/usr/bin/go", tmp_path / "caddy")
    assert kommando == [
        "/usr/bin/go", "build", "-trimpath", "-ldflags", "-s -w", "-o", str(tmp_path / "caddy"), "."
    ]


def test_ohne_go_klare_meldung(monkeypatch):
    monkeypatch.setattr(cb.shutil, "which", lambda _: None)
    with pytest.raises(SystemExit, match=r"Go nicht gefunden.*go\.mod"):
        cb.finde_go()


def test_baue_laeuft_im_modulordner_mit_der_go_umgebung(monkeypatch, tmp_path):
    lauf = Aufrufe(lambda *_: (0, "", ""))
    monkeypatch.setattr(cb.subprocess, "run", lauf)
    ausgabe = tmp_path / "bin" / "caddy.exe"
    cb.baue("go", cb.ZIELE["windows"], ausgabe)
    (kommando, kwargs), = lauf.aufrufe
    assert kommando == cb.bau_kommando("go", ausgabe) and kwargs["cwd"] == cb.GO_MODUL
    assert kwargs["env"]["GOOS"] == "windows" and kwargs["env"]["GOFLAGS"] == "-mod=readonly"
    assert ausgabe.parent.is_dir()


def test_fehlgeschlagener_bau_bricht_ab(monkeypatch, tmp_path):
    monkeypatch.setattr(cb.subprocess, "run", Aufrufe(lambda *_: (1, "", "go.mod requires go >= 9")))
    with pytest.raises(SystemExit, match="go build ist fehlgeschlagen"):
        cb.baue("go", cb.ZIELE["linux"], tmp_path / "caddy")


@pytest.mark.parametrize("ausgabe, erwartet", [
    (GO_VERSION_AUSGABE, True),
    (GO_VERSION_AUSGABE.replace("caddy-dns/desec", "caddy-dns/andere"), False),
    ("\tdep\tgithub.com/caddy-dns/desec-fork\tv1.1.1\n", False),  # nur der genaue Modulpfad zählt
    ("\tmod\tgithub.com/caddy-dns/desec\t(devel)\n", False),  # als Zeile `mod` ist es nicht eingebunden
    ("", False),
])
def test_modul_wird_in_go_version_erkannt(ausgabe, erwartet):
    assert cb.enthaelt_modul(ausgabe) is erwartet


def test_fremdes_ziel_wird_nicht_ausgefuehrt_sondern_mit_go_version_geprueft(monkeypatch, tmp_path):
    lauf = Aufrufe(lambda *_: (0, GO_VERSION_AUSGABE, ""))
    monkeypatch.setattr(cb.subprocess, "run", lauf)
    monkeypatch.setattr(cb, "laeuft_hier", lambda _: False)
    cb.pruefe_modul("go", cb.ZIELE["windows"], tmp_path / "caddy.exe")
    assert [k[:3] for k, _ in lauf.aufrufe] == [["go", "version", "-m"]]


def test_fehlendes_modul_bricht_ab_auch_beim_fremden_ziel(monkeypatch, tmp_path):
    monkeypatch.setattr(cb.subprocess, "run", Aufrufe(lambda *_: (0, "\tdep\tandere/sache\tv1\n", "")))
    monkeypatch.setattr(cb, "laeuft_hier", lambda _: False)
    with pytest.raises(SystemExit, match="fehlt im Programm"):
        cb.pruefe_modul("go", cb.ZIELE["windows"], tmp_path / "caddy.exe")


@pytest.mark.parametrize("module, ok", [("http.handlers.file_server\ndns.providers.desec\n", True), ("http\n", False)])
def test_eigenes_ziel_wird_mit_list_modules_geprueft(monkeypatch, tmp_path, module, ok):
    def antwort(kommando, _):
        return (0, GO_VERSION_AUSGABE if kommando[0] == "go" else module, "")

    lauf = Aufrufe(antwort)
    monkeypatch.setattr(cb.subprocess, "run", lauf)
    monkeypatch.setattr(cb, "laeuft_hier", lambda _: True)
    caddy = tmp_path / "caddy"
    if ok:
        cb.pruefe_modul("go", cb.ZIELE["linux"], caddy)
    else:
        with pytest.raises(SystemExit, match="dns.providers.desec"):
            cb.pruefe_modul("go", cb.ZIELE["linux"], caddy)
    assert [str(caddy), "list-modules"] in [k for k, _ in lauf.aufrufe]


@pytest.mark.parametrize("system, maschine, ziel, erwartet", [
    ("linux", "x86_64", "linux", True),
    ("linux", "x86_64", "windows", False),
    ("linux", "aarch64", "linux", False),
    ("nt", "AMD64", "windows", True),
    ("nt", "AMD64", "linux", False),
])
def test_ausfuehrbar_nur_auf_gleichem_system(monkeypatch, system, maschine, ziel, erwartet):
    monkeypatch.setattr(cb.os, "name", system)
    monkeypatch.setattr(cb.sys, "platform", "win32" if system == "nt" else "linux")
    monkeypatch.setattr(cb.platform, "machine", lambda: maschine)
    assert cb.laeuft_hier(cb.ZIELE[ziel]) is erwartet


def test_validieren_nimmt_die_umgebung_des_startfensters_und_prueft_dass_ohne_sie_nichts_geht(monkeypatch, tmp_path):
    def antwort(kommando, kwargs):
        # Wie Caddy: gültig nur mit den Variablen des Startfensters
        return (0 if {"MELDI_HOST", "MELDI_CADDY_DIR"} <= kwargs["env"].keys() else 1, "", "Fehler")

    lauf = Aufrufe(antwort)
    monkeypatch.setattr(cb.subprocess, "run", lauf)
    monkeypatch.setattr(cb, "erzeuge_testzertifikat", lambda ordner, name: (ordner / "a.crt", ordner / "a.key"))
    monkeypatch.setenv("MELDI_HOST", "nicht-hier")  # aus der Umgebung des Aufrufers darf nichts durchschlagen
    cb.validiere_caddyfiles(tmp_path / "caddy", tmp_path)
    mit = [(k, kw["env"]) for k, kw in lauf.aufrufe if "MELDI_HOST" in kw["env"]]
    assert [Path(k[-1]).name for k, _ in mit] == list(cb.CADDYFILES)
    assert all(k[1:4] == ["validate", "--adapter", "caddyfile"] for k, _ in mit)
    assert all(env["MELDI_HOST"] == "192.168.8.10" and env["MELDI_TLS_CERT"].endswith("a.crt") for _, env in mit)
    assert len(lauf.aufrufe) == 2 * len(cb.CADDYFILES)


def test_ungueltiges_caddyfile_bricht_ab(monkeypatch, tmp_path):
    monkeypatch.setattr(cb.subprocess, "run", Aufrufe(lambda *_: (1, "", "Caddyfile:3: unbekannt")))
    monkeypatch.setattr(cb, "erzeuge_testzertifikat", lambda ordner, name: (ordner / "a.crt", ordner / "a.key"))
    with pytest.raises(SystemExit, match=r"(?s)Caddyfile: caddy validate schlägt fehl.*unbekannt"):
        cb.validiere_caddyfiles(tmp_path / "caddy", tmp_path)


def test_leere_validierung_wird_erkannt(monkeypatch, tmp_path):
    """Validiert Caddy auch ohne Umgebung, prüft der Aufruf nichts und darf nicht als grün gelten."""
    monkeypatch.setattr(cb.subprocess, "run", Aufrufe(lambda *_: (0, "", "")))
    monkeypatch.setattr(cb, "erzeuge_testzertifikat", lambda ordner, name: (ordner / "a.crt", ordner / "a.key"))
    with pytest.raises(SystemExit, match="Prüfung ist leer"):
        cb.validiere_caddyfiles(tmp_path / "caddy", tmp_path)


def test_testzertifikat_braucht_openssl(monkeypatch, tmp_path):
    monkeypatch.setattr(cb.shutil, "which", lambda _: None)
    with pytest.raises(SystemExit, match="openssl nicht gefunden"):
        cb.erzeuge_testzertifikat(tmp_path, "x")


def test_fehlgeschlagenes_openssl_bricht_mit_dessen_meldung_ab(monkeypatch, tmp_path):
    monkeypatch.setattr(cb.shutil, "which", lambda _: "/usr/bin/openssl")
    monkeypatch.setattr(cb.subprocess, "run", Aufrufe(lambda *_: (1, "", "unknown option -pkeyopt")))
    with pytest.raises(SystemExit, match=r"(?s)openssl konnte.*unknown option"):
        cb.erzeuge_testzertifikat(tmp_path, "x")


# --- Lizenztexte der eingebundenen Module ---


def _modul(wurzel: Path, pfad: str, version: str, dateien: dict[str, str]) -> cb.Modul:
    ordner = wurzel / f"{pfad.replace('/', '_')}@{version}"
    ordner.mkdir(parents=True)
    for name, inhalt in dateien.items():
        (ordner / name).write_text(inhalt, encoding="utf-8")
    return cb.Modul(pfad, version, ordner)


def test_go_list_zeilen_werden_zu_sortierten_modulen_ohne_doppelte():
    ausgabe = (
        "b.example/z\tv1.0.0\t/pfad mit Leerzeichen/z\n\na.example/y\tv2.1.0\t/m/y\nb.example/z\tv1.0.0\t/pfad mit Leerzeichen/z\n"
        "kaputte zeile\n"
    )
    assert cb.parse_module(ausgabe) == [
        cb.Modul("a.example/y", "v2.1.0", Path("/m/y")), cb.Modul("b.example/z", "v1.0.0", Path("/pfad mit Leerzeichen/z"))
    ]
    assert cb.parse_module("") == []


def test_lizenzdateien_sind_lizenz_copying_und_notice_nur_im_modulordner(tmp_path):
    modul = _modul(tmp_path, "x.example/m", "v1", {
        "LICENSE": "a", "license.md": "b", "COPYING.txt": "c", "NOTICE": "d", "README.md": "e", "main.go": "f",
    })
    (modul.ordner / "unter").mkdir()
    (modul.ordner / "unter" / "LICENSE").write_text("tief", encoding="utf-8")
    assert [d.name for d in cb.lizenzdateien(modul.ordner)] == ["COPYING.txt", "LICENSE", "NOTICE", "license.md"]
    assert cb.lizenzdateien(tmp_path / "gibtsnicht") == []


def test_lizenztext_nennt_je_modul_pfad_und_version_und_beginnt_mit_go(tmp_path):
    a = _modul(tmp_path, "a.example/a", "v1.2.3", {"LICENSE": "Text A", "NOTICE": "Hinweis A"})
    b = _modul(tmp_path, "b.example/b", "v0.0.0-2020", {"LICENCE": "Text B"})
    go = tmp_path / "GO_LICENSE"
    go.write_text("Text Go", encoding="utf-8")
    text = cb.sammle_lizenzen([a, b], go)
    reihenfolge = ["Go (Standardbibliothek)", "a.example/a v1.2.3 - LICENSE", "a.example/a v1.2.3 - NOTICE",
                   "b.example/b v0.0.0-2020 - LICENCE"]
    assert [text.index(x) for x in reihenfolge] == sorted(text.index(x) for x in reihenfolge)
    assert all(x in text for x in ("Text Go", "Text A", "Hinweis A", "Text B"))


def test_modul_ohne_lizenzdatei_bricht_ab_und_nennt_es(tmp_path):
    mit = _modul(tmp_path, "a.example/a", "v1", {"LICENSE": "x"})
    ohne = _modul(tmp_path, "b.example/ohne", "v2", {"README.md": "nichts"})
    go = tmp_path / "L"
    go.write_text("Go", encoding="utf-8")
    with pytest.raises(SystemExit, match=r"(?s)Keine Lizenzdatei.*b\.example/ohne v2") as fehler:
        cb.sammle_lizenzen([mit, ohne], go)
    assert "a.example/a" not in str(fehler.value)
    with pytest.raises(SystemExit, match="Go"):
        cb.sammle_lizenzen([mit], tmp_path / "fehlt")


def test_lizenzen_kommen_aus_go_list_des_ziels_und_stehen_neben_dem_programm(monkeypatch, tmp_path):
    modul = _modul(tmp_path, "a.example/a", "v1", {"LICENSE": "Text A"})
    goroot = tmp_path / "goroot"
    goroot.mkdir()
    (goroot / "LICENSE").write_text("Text Go", encoding="utf-8")

    def antwort(kommando, _):
        if kommando[1:3] == ["list", "-deps"]:
            return (0, f"{modul.pfad}\t{modul.version}\t{modul.ordner}\n", "")
        return (0, f"{goroot}\n", "")

    lauf = Aufrufe(antwort)
    monkeypatch.setattr(cb.subprocess, "run", lauf)
    (tmp_path / "bin").mkdir()
    ziel = cb.schreibe_lizenzen("go", cb.ZIELE["windows"], tmp_path / "bin" / "caddy.exe")
    assert ziel == tmp_path / "bin" / "caddy-lizenzen-windows.txt"
    assert "Text A" in ziel.read_text(encoding="utf-8") and "Text Go" in ziel.read_text(encoding="utf-8")
    assert all(kw["env"]["GOOS"] == "windows" and kw["cwd"] == cb.GO_MODUL for _, kw in lauf.aufrufe)
    assert cb.lizenz_ausgabe(Path("x/caddy"), cb.ZIELE["linux"]).name == "caddy-lizenzen-linux.txt"


def test_fehlgeschlagenes_go_list_bricht_ab(monkeypatch, tmp_path):
    monkeypatch.setattr(cb.subprocess, "run", Aufrufe(lambda *_: (1, "", "kaputt")))
    with pytest.raises(SystemExit, match="go list schlägt fehl"):
        cb.schreibe_lizenzen("go", cb.ZIELE["linux"], tmp_path / "caddy")
    assert not list(tmp_path.glob("*.txt"))


def test_validiere_bricht_vor_dem_bau_ab_wenn_das_ziel_nicht_laeuft(monkeypatch, tmp_path):
    monkeypatch.setattr(cb, "laeuft_hier", lambda _: False)
    monkeypatch.setattr(cb, "baue", lambda *_: pytest.fail("gebaut"))
    with pytest.raises(SystemExit, match="nicht ausführen"):
        cb.main(["--ziel", "windows", "--validiere", "--ausgabe", str(tmp_path / "caddy.exe")])


def test_main_baut_prueft_und_validiert_in_dieser_reihenfolge(monkeypatch, tmp_path):
    schritte = []
    monkeypatch.setattr(cb, "finde_go", lambda: "go")
    monkeypatch.setattr(cb, "laeuft_hier", lambda _: True)
    monkeypatch.setattr(cb, "baue", lambda go, ziel, ausgabe: schritte.append(("baue", ziel.goos, ausgabe.name)))
    monkeypatch.setattr(cb, "pruefe_modul", lambda go, ziel, ausgabe: schritte.append(("modul", ausgabe.name)))
    monkeypatch.setattr(cb, "schreibe_lizenzen", lambda go, ziel, ausgabe: schritte.append(("lizenzen", ausgabe.name)))
    monkeypatch.setattr(cb, "validiere_caddyfiles", lambda caddy: schritte.append(("validiere", caddy.name)))
    assert cb.main(["--ziel", "linux", "--validiere", "--ausgabe", str(tmp_path / "x" / "caddy")]) == 0
    assert schritte == [("baue", "linux", "caddy"), ("modul", "caddy"), ("lizenzen", "caddy"), ("validiere", "caddy")]


# --- Das Go-Modul und die Verdrahtung in CI und Dependabot ---


def _modulversion(go_mod: str, modul: str) -> str:
    """Version aus der require-Zeile, nur Releases (vX.Y.Z), keine Pseudo-Versionen oder Vorabversionen."""
    treffer = re.search(rf"^\s*{re.escape(modul)} (v\d+\.\d+\.\d+)(?: // indirect)?$", go_mod, re.MULTILINE)
    assert treffer, f"{modul} fehlt in go.mod oder hat keine Release-Version"
    return treffer.group(1)


def test_go_modul_pinnt_caddy_und_das_desec_modul():
    # Keine feste Nummer: Dependabot hebt die Versionen an (Gruppe caddy), der Test darf das nicht blockieren.
    modul = PROJECT_DIR / "deploy" / "caddy"
    go_mod = (modul / "go.mod").read_text(encoding="utf-8")
    assert "replace " not in go_mod, "kein replace, sonst baut CI etwas anderes als das veröffentlichte Modul"
    assert any(z.startswith("go 1.") and z.count(".") == 2 for z in go_mod.splitlines()), "go-Zeile ohne Patchversion"
    go_sum = (modul / "go.sum").read_text(encoding="utf-8")
    for name in ("github.com/caddyserver/caddy/v2", "github.com/caddy-dns/desec", "github.com/libdns/desec"):
        assert f"{name} {_modulversion(go_mod, name)} h1:" in go_sum, f"go.sum passt nicht zu go.mod ({name})"
    quelle = (modul / "main.go").read_text(encoding="utf-8")
    assert "caddycmd.Main()" in quelle
    assert '_ "github.com/caddyserver/caddy/v2/modules/standard"' in quelle and '_ "github.com/caddy-dns/desec"' in quelle


def test_gebaute_programme_sind_gitignoriert_und_nicht_versioniert():
    ignoriert = (PROJECT_DIR / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert "deploy/bin/" in ignoriert
    assert not any(v.startswith("deploy/bin") for v in sys.modules["paket"].VERSIONIERT)


def _go_linie() -> str:
    """`go-version: "1.26.x"` passend zur Mindestversion `go 1.26.12` in go.mod: gleiche Linie, neuester Patch."""
    zeile = next(z for z in (PROJECT_DIR / "deploy" / "caddy" / "go.mod").read_text(encoding="utf-8").splitlines()
                 if z.startswith("go 1."))
    return f'go-version: "{".".join(zeile.split()[1].split(".")[:2])}.x"'


def test_ci_job_caddy_build_laeuft_immer_und_pinnt_setup_go():
    text = (PROJECT_DIR / ".github" / "workflows" / "tests.yml").read_text(encoding="utf-8")
    job = text[text.index("  caddy-build:"):]
    job = job[: job.index("\n  regression:")] if "\n  regression:" in job else job
    assert "name: Caddy-Build" in job and "ubuntu-latest" in job
    assert "paths" not in text.split("jobs:")[0] and "paths:" not in job  # Pflichtprüfung: nie übersprungen
    assert "pull_request.head.repo.full_name != github.repository" in job  # wie die anderen Jobs, nie doppelt
    assert _go_linie() in job and "check-latest: true" in job
    for zeile in text.splitlines():
        if "actions/setup-go@" in zeile:
            assert len(zeile.split("@")[1].split()[0]) == 40, "setup-go muss auf einen Commit gepinnt sein"
    for befehl in ("caddy_bauen.py --ziel linux --validiere", "caddy_bauen.py --ziel windows", "go mod verify"):
        assert befehl in job
    assert "skip" not in job.lower()


def test_release_baut_caddy_vor_dem_paket():
    text = (PROJECT_DIR / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    # Ändert sich der Bau, läuft der Paketbau mit Rauchtest, sonst fiele ein Fehler erst beim nächsten Tag auf
    assert text.count("      - tools/caddy_bauen.py\n") == 2
    assert text.index("caddy_bauen.py --ziel windows") < text.index("paket.py bauen")
    assert _go_linie() in text and "check-latest: true" in text


def test_dependabot_pflegt_das_go_modul_gruppiert_und_mit_wartezeit():
    zeilen = (PROJECT_DIR / ".github" / "dependabot.yml").read_text(encoding="utf-8")
    eintrag = zeilen[zeilen.index("package-ecosystem: gomod"):]
    eintrag = eintrag.split("  - package-ecosystem:")[0]
    assert "directory: /deploy/caddy" in eintrag and "interval: monthly" in eintrag
    assert "default-days: 7" in eintrag and "caddy:" in eintrag and "Handtest" in zeilen
    # Sicherheitsupdates ignorieren die normale Gruppe, ohne eigene Gruppe kommt je Abhängigkeit ein PR.
    assert "caddy-sicherheit:" in eintrag and "applies-to: security-updates" in eintrag
