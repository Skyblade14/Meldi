"""Ausgabe des Reviewers lesen: claude -p liefert die Befunde je nach Version unterschiedlich verpackt."""

import importlib
import json
from pathlib import Path

import pytest

HARNESS = Path(__file__).resolve().parents[2] / "tools" / "harness"
BEFUNDE = {"befunde": [{"datei": "a.py", "zeile": 3, "schwere": "hoch", "text": "kaputt", "vorschlag": "heilen"}]}


@pytest.fixture
def review(monkeypatch):
    monkeypatch.syspath_prepend(str(HARNESS))
    return importlib.import_module("review")


def ausgabe(**felder) -> str:
    return json.dumps({"type": "result", "subtype": "success", "is_error": False, **felder})


def test_befunde_im_json_codeblock_werden_gelesen(review):
    text = "```json\n" + json.dumps(BEFUNDE) + "\n```"
    assert review._befunde_aus_ausgabe(ausgabe(result=text)) == BEFUNDE["befunde"]


def test_befunde_mit_text_um_den_codeblock_werden_gelesen(review):
    text = "Hier die Befunde:\n\n```json\n" + json.dumps(BEFUNDE) + "\n```\nEnde."
    assert review._befunde_aus_ausgabe(ausgabe(result=text)) == BEFUNDE["befunde"]


def test_strukturierte_ausgabe_hat_vorrang(review):
    assert review._befunde_aus_ausgabe(ausgabe(structured_output=BEFUNDE, result="egal")) == BEFUNDE["befunde"]


def test_ergebnis_ohne_json_bleibt_ein_fehler(review):
    with pytest.raises(ValueError, match="kein gültiges JSON"):
        review._befunde_aus_ausgabe(ausgabe(result="Ich habe nichts gefunden."))
