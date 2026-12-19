"""Paketbau und Release-Vorbereitung. Installer und Windows-Abläufe prüft der Rauchtest in release.yml."""

import importlib.util
import json
import os
import re
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

from app.config import PROJECT_DIR, installierte_version
from app.starter import prozesse

spec = importlib.util.spec_from_file_location("paket", PROJECT_DIR / "tools" / "paket.py")
paket = importlib.util.module_from_spec(spec)
sys.modules["paket"] = paket  # dataclass sucht das Modul dort
spec.loader.exec_module(paket)

CHANGELOG = "# Änderungen\n\n## Unveröffentlicht\n\n- Neu\n\n## 0.1.0 (2026-01-01)\n\n- Alt\n"


def projekt(wurzel: Path, version: str = "0.2.0-rc.1", changelog: str | None = None) -> Path:
    (wurzel / "backend").mkdir(parents=True)
    (wurzel / "frontend").mkdir()
    (wurzel / "backend" / "pyproject.toml").write_text(
        f'[project]\nname = "meldi"\nversion = "{version}"\n\n[tool.x]\nversion = "bleibt"\n', encoding="utf-8"
    )
    (wurzel / "backend" / "uv.lock").write_text(
        f'[[package]]\nname = "meldi"\nversion = "{paket.pep440(version)}"\n', encoding="utf-8"
    )
    (wurzel / "frontend" / "package.json").write_text(json.dumps({"version": version}), encoding="utf-8")
    (wurzel / "frontend" / "package-lock.json").write_text(
        json.dumps({"version": version, "packages": {"": {"version": version}}}), encoding="utf-8"
    )
    inhalt = changelog if changelog is not None else f"# Änderungen\n\n## {version} (2026-11-09)\n\n- Neu\n"
    (wurzel / "CHANGELOG.md").write_text(inhalt, encoding="utf-8")
    return wurzel


def test_passendes_tag_hat_keine_fehler(tmp_path):
    assert paket.pruefe_tag("v0.2.0-rc.1", projekt(tmp_path)) == []


@pytest.mark.parametrize("tag", ["0.2.0", "v0.2", "v0.2.0-beta", "v0.2.0-rc.1;rm", "v10.0.0.1"])
def test_falsches_tagformat(tmp_path, tag):
    assert "erwartet" in paket.pruefe_tag(tag, projekt(tmp_path))[0]


def test_tag_muss_zur_version_passen(tmp_path):
    fehler = paket.pruefe_tag("v0.3.0", projekt(tmp_path))
    assert any("pyproject" in f for f in fehler) and any("package.json" in f for f in fehler)
    assert any("uv.lock" in f for f in fehler) and any("CHANGELOG" in f for f in fehler)


def test_leerer_changelog_abschnitt_blockiert(tmp_path):
    wurzel = projekt(tmp_path, changelog="## 0.2.0-rc.1 (2026-11-09)\n\n## 0.1.0\n\n- Alt\n")
    assert any("CHANGELOG" in f for f in paket.pruefe_tag("v0.2.0-rc.1", wurzel))


def test_notizen_enthalten_warnung_und_nur_den_eigenen_abschnitt(tmp_path):
    wurzel = projekt(tmp_path, changelog="## 0.2.0-rc.1 (2026-11-09)\n\n- Neu\n\n## 0.1.0 (2026-01-01)\n\n- Alt\n")
    notizen = paket.release_notizen("v0.2.0-rc.1", wurzel)
    assert "keine Zugangsprüfung" in notizen and "- Neu" in notizen and "- Alt" not in notizen


def test_setze_version_aendert_alle_manifeste(tmp_path):
    wurzel = projekt(tmp_path, version="0.1.0", changelog=CHANGELOG)
    paket.setze_version("0.2.0-rc.1", wurzel)

    pyproject = (wurzel / "backend" / "pyproject.toml").read_text(encoding="utf-8")
    assert 'version = "0.2.0-rc.1"' in pyproject and 'version = "bleibt"' in pyproject
    lock = json.loads((wurzel / "frontend" / "package-lock.json").read_text(encoding="utf-8"))
    assert lock["version"] == lock["packages"][""]["version"] == "0.2.0-rc.1"
    changelog = (wurzel / "CHANGELOG.md").read_text(encoding="utf-8")
    assert re.search(r"## Unveröffentlicht\n\n## 0\.2\.0-rc\.1 \(\d{4}-\d{2}-\d{2}\)\n\n- Neu\n\n## 0\.1\.0", changelog)


def test_leerer_changelog_blockiert_das_setzen(tmp_path):
    wurzel = projekt(tmp_path, version="0.1.0", changelog="## Unveröffentlicht\n\n## 0.1.0\n\n- Alt\n")
    with pytest.raises(SystemExit, match="leer"):
        paket.setze_version("0.2.0", wurzel)
    assert 'version = "0.1.0"' in (wurzel / "backend" / "pyproject.toml").read_text(encoding="utf-8")


def test_kandidat_wird_ohne_neue_eintraege_stabil():
    text = "## Unveröffentlicht\n\n## 0.2.0-rc.1 (2026-11-09)\n\n- Neu\n"
    neu = paket.schliesse_changelog(text, "0.2.0", "2026-11-10")
    assert "## 0.2.0 (2026-11-10)\n\nKeine Änderungen" in neu and "- Neu" in neu


def test_vollstaendige_paketnamen_sind_erlaubt():
    assert paket.pruefe_paketnamen([*paket.PFLICHT, "frontend/dist/assets/start.js"]) == []


@pytest.mark.parametrize(
    "name",
    [
        "backend/.env", "backend/.env.local", "data/einsaetze/x/meldi.db", "backend/app/x.pyc", "root.crt",
        "backend/tests/test_api.py", "aufnahme.webm", "backend/.venv/pyvenv.cfg", "foto.JPG",
    ],
)
def test_sensible_dateien_blockieren_das_paket(name):
    assert any(name in f for f in paket.pruefe_paketnamen([*paket.PFLICHT, name]))


def test_fehlende_pflichtdatei_blockiert_das_paket():
    namen = [n for n in paket.PFLICHT if n != "deploy/bin/caddy.exe"]
    assert any("caddy.exe" in f for f in paket.pruefe_paketnamen(namen))


def test_werkzeuge_liefern_alle_programme_und_lizenzen():
    """Caddy kommt nicht aus WERKZEUGE, sondern aus dem eigenen Build (`tools/caddy_bauen.py`), samt Lizenzen aus dem Repo."""
    geliefert = {name for download in paket.WERKZEUGE for name in download.inhalt.values()}
    programme = {name for name in paket.PFLICHT if name.startswith("deploy/bin/")}
    assert programme == {"deploy/bin/caddy.exe", "deploy/bin/uv.exe"}
    assert programme - {paket.CADDY} <= geliefert and paket.CADDY not in geliefert
    assert "lizenzen/uv-LICENSE-MIT.txt" in geliefert and not any("lego" in name for name in geliefert)
    assert paket.CADDY_LIZENZEN_IM_PAKET in paket.PFLICHT and paket.CADDY_LIZENZEN_IM_PAKET not in geliefert
    assert not any(v.startswith("lizenzen") for v in paket.VERSIONIERT)  # nichts doppelt im Repository
    assert "deploy/Caddyfile.desec" in paket.VERSIONIERT and "deploy/Caddyfile.desec" in paket.PFLICHT
    assert not any("lego" in name or "zertifikat" in name for name in (*paket.VERSIONIERT, *paket.PFLICHT))


def test_positivliste_laesst_nur_app_dateien_durch():
    namen = paket.versionierte_dateien(PROJECT_DIR)
    assert "backend/app/main.py" in namen and "backend/uv.lock" in namen
    assert not [n for n in namen if n.startswith(("backend/tests/", "tools/", "docs/", ".github/", "frontend/src/"))]


def _projekt_zum_bauen(tmp_path: Path, mit_caddy: bool = True, mit_lizenzen: bool = True) -> Path:
    wurzel = tmp_path / "repo"
    (wurzel / "frontend" / "dist").mkdir(parents=True)
    (wurzel / "deploy" / "bin").mkdir(parents=True)
    (wurzel / "backend").mkdir()
    (wurzel / "frontend" / "dist" / "index.html").write_text("<html>", encoding="utf-8")
    (wurzel / "deploy" / "installieren.cmd").write_bytes(b"@echo off\necho hallo\n")
    (wurzel / "backend" / "pyproject.toml").write_text('[project]\nversion = "1.2.3"\n', encoding="utf-8")
    (wurzel / "backend" / ".env").write_text("GEHEIM=1\n", encoding="utf-8")
    if mit_caddy:
        (wurzel / "deploy" / "bin" / "caddy.exe").write_bytes(b"MZ-gebaut")
    if mit_lizenzen:
        (wurzel / "deploy" / "bin" / "caddy-lizenzen-windows.txt").write_text("Lizenzen", encoding="utf-8")
    return wurzel


def test_bau_nimmt_den_gebauten_caddy_ins_paket(tmp_path, monkeypatch):
    monkeypatch.setattr(paket, "WERKZEUGE", [])
    monkeypatch.setattr(paket, "PFLICHT", ("VERSION", paket.CADDY, paket.CADDY_LIZENZEN_IM_PAKET))
    monkeypatch.setattr(paket, "versionierte_dateien", lambda _: [])
    ziel = paket.bauen(tmp_path / "ausgabe", _projekt_zum_bauen(tmp_path))
    with zipfile.ZipFile(ziel) as archiv:
        assert archiv.read("meldi-1.2.3/deploy/bin/caddy.exe") == b"MZ-gebaut"
        assert archiv.read("meldi-1.2.3/lizenzen/caddy-lizenzen.txt") == b"Lizenzen"


@pytest.mark.parametrize("mit_caddy, mit_lizenzen, fehlt", [
    (False, True, "caddy.exe"), (True, False, "caddy-lizenzen-windows.txt"), (False, False, "caddy.exe"),
])
def test_bau_ohne_gebauten_caddy_oder_lizenzen_bricht_ab(tmp_path, monkeypatch, mit_caddy, mit_lizenzen, fehlt):
    monkeypatch.setattr(paket, "versionierte_dateien", lambda _: [])
    ausgabe = tmp_path / "ausgabe"
    with pytest.raises(SystemExit, match=rf"{re.escape(fehlt)} fehlt.*caddy_bauen\.py"):
        paket.bauen(ausgabe, _projekt_zum_bauen(tmp_path, mit_caddy, mit_lizenzen))
    assert not list(ausgabe.glob("*.zip"))


def test_bau_schreibt_version_und_crlf(tmp_path, monkeypatch):
    monkeypatch.setattr(paket, "WERKZEUGE", [])
    monkeypatch.setattr(paket, "PFLICHT", ("VERSION", "installieren.cmd"))
    monkeypatch.setattr(paket, "versionierte_dateien", lambda _: [])
    ziel = paket.bauen(tmp_path / "ausgabe", _projekt_zum_bauen(tmp_path))

    assert ziel.name == "meldi-1.2.3-windows-x64.zip"
    with zipfile.ZipFile(ziel) as archiv:
        namen = archiv.namelist()
        assert archiv.read("meldi-1.2.3/VERSION") == b"1.2.3\n"
        assert archiv.read("meldi-1.2.3/backend/.python-version").decode().strip() == paket.PYTHON_VERSION
        assert archiv.read("meldi-1.2.3/installieren.cmd") == b"@echo off\r\necho hallo\r\n"
    assert "meldi-1.2.3/backend/.env" not in namen


def test_falsche_pruefsumme_bricht_ab(tmp_path):
    quelle = tmp_path / "werkzeug.zip"
    quelle.write_bytes(b"manipuliert")
    download = paket.Download(quelle.as_uri(), "0" * 64)
    with pytest.raises(SystemExit, match="Prüfsumme"):
        paket.lade(download, tmp_path / "cache")
    assert not list((tmp_path / "cache").iterdir())


def test_werkzeuge_sind_https_und_gepinnt():
    for download in paket.WERKZEUGE:
        assert download.url.startswith("https://") and "latest" not in download.url
        assert re.fullmatch(r"[0-9a-f]{64}", download.sha256)


@pytest.mark.parametrize("name", ["installieren.ps1", "installieren.cmd"])
def test_installer_ist_ascii(name):
    """PowerShell 5.1 liest Dateien ohne BOM als ANSI, Umlaute würden die Syntax zerstören."""
    (PROJECT_DIR / "deploy" / name).read_bytes().decode("ascii")


def test_installer_nutzt_keine_powershell7_syntax():
    text = (PROJECT_DIR / "deploy" / "installieren.ps1").read_text(encoding="utf-8")
    ohne_kommentare = "\n".join(z for z in text.splitlines() if not z.lstrip().startswith("#"))
    assert not re.search(r"\?\?|\?\.|\|\|| && ", ohne_kommentare)


def test_installierte_version(tmp_path):
    assert installierte_version(tmp_path) is None
    (tmp_path / "VERSION").write_text("0.2.0\n", encoding="utf-8")
    assert installierte_version(tmp_path) == "0.2.0"


def test_caddy_pruefumgebung_setzt_die_variablen_des_caddyfiles(tmp_path):
    umgebung = paket.caddy_pruefumgebung(tmp_path / "data" / "caddy", {"X": "y"})
    assert umgebung == {
        "X": "y", "MELDI_HOST": "192.168.8.10", "MELDI_CADDY_DIR": (tmp_path / "data" / "caddy").as_posix(),
    }


def test_caddy_pruefumgebung_nennt_auf_wunsch_die_desec_variablen(tmp_path):
    umgebung = paket.caddy_pruefumgebung(tmp_path / "caddy", {}, desec=True)
    assert umgebung["MELDI_HOSTS"].split()[0] == umgebung["MELDI_HOST"] and umgebung["DESEC_TOKEN"]
    assert umgebung["MELDI_ACME_CA"].startswith("https://") and "MELDI_EMAIL_OPTION" in umgebung
    assert "DESEC_TOKEN" not in paket.caddy_pruefumgebung(tmp_path / "caddy", {})


@pytest.mark.skipif(prozesse.caddy_programm() is None, reason="caddy nicht installiert")
def test_caddyfile_ist_mit_der_pruefumgebung_gueltig_und_ohne_nicht(tmp_path):
    """Der Rauchtest ruft `caddy validate` mit dieser Umgebung auf. Ohne `MELDI_CADDY_DIR` scheitert das Caddyfile."""
    caddyfile = PROJECT_DIR / "deploy" / "Caddyfile"
    kommando = [prozesse.caddy_programm(), "validate", "--adapter", "caddyfile", "--config", str(caddyfile)]
    ohne = {k: v for k, v in os.environ.items() if k not in {"MELDI_CADDY_DIR", "MELDI_HOST"}}
    assert subprocess.run(kommando, env=ohne, capture_output=True).returncode != 0
    mit = paket.caddy_pruefumgebung(tmp_path / "caddy", ohne)
    ergebnis = subprocess.run(kommando, env=mit, capture_output=True, text=True)
    assert ergebnis.returncode == 0, ergebnis.stderr
