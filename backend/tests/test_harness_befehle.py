"""Unterbefehle der Harness: Module melden sich selbst über BEFEHL an."""

import importlib.util
import sys
from pathlib import Path

import pytest

HARNESS = Path(__file__).resolve().parents[2] / "tools" / "harness"


@pytest.fixture
def harness(monkeypatch):
    monkeypatch.syspath_prepend(str(HARNESS))
    spec = importlib.util.spec_from_file_location("harness_cli", HARNESS / "harness.py")
    modul = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modul)
    return modul


def schreibe_modul(ordner: Path, name: str, befehl: str) -> None:
    (ordner / f"{name}.py").write_text(
        "def einrichten(parser):\n"
        f"    parser.set_defaults(func=lambda args: 42)\n\n"
        f"BEFEHL = ({befehl!r}, einrichten)\n",
        encoding="utf-8",
    )


def test_modul_mit_befehl_wird_als_unterbefehl_gefunden(harness, tmp_path, monkeypatch):
    schreibe_modul(tmp_path, "erweiterung_probe_a", "probe-a")
    (tmp_path / "ohne_befehl_probe.py").write_text("X = 1\n", encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    gefunden = harness.lade_erweiterungen(tmp_path, None)
    assert list(gefunden) == ["probe-a"]
    assert callable(gefunden["probe-a"])


def test_doppelter_unterbefehl_faellt_auf(harness, tmp_path, monkeypatch):
    schreibe_modul(tmp_path, "erweiterung_probe_b", "check")
    monkeypatch.syspath_prepend(str(tmp_path))
    with pytest.raises(ValueError, match="check"):
        harness.lade_erweiterungen(tmp_path, None)


def test_feste_unterbefehle_bleiben_ohne_erweiterungen(harness, capsys):
    with pytest.raises(SystemExit):
        harness.main(["--help"])
    hilfe = capsys.readouterr().out
    for name in ("check", "run", "status", "hinweis", "abbrechen"):
        assert name in hilfe
