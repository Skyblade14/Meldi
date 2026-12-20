"""Jedes Modell des Katalogs mit echten Gewichten laden und kurz erkennen. Langsam, lädt alle Modelle in den RAM,
nur mit MELDI_TEST_MODELLE=1 (`python tools/regression.py modelle`). Die Gewichte müssen im Modellordner liegen
(Vorgabe data/models, sonst MELDI_TEST_MODELLE_DIR) und das Extra `cohere` muss installiert sein."""

import gc
import os
from pathlib import Path

import pytest

from app.config import Settings
from app.stt import fabrik, katalog
from app.stt.vocabulary import hint_for_field

SYNTH = Path(__file__).resolve().parents[2] / "tools" / "stt_bench" / "audio" / "synth"
MODELLE = Path(os.environ.get("MELDI_TEST_MODELLE_DIR") or Path(__file__).resolve().parents[2] / "data" / "models")

pytestmark = [
    pytest.mark.slow,
    pytest.mark.skipif(os.environ.get("MELDI_TEST_MODELLE") != "1", reason="MELDI_TEST_MODELLE=1 setzen"),
]


@pytest.fixture(params=katalog.KATALOG, ids=lambda m: m.kennung, scope="module")
def engine(request):
    modell = request.param
    # Mit MELDI_TEST_MODELLE=1 ist Fehlendes ein Fehler und kein Überspringen: Sonst wäre ein leerer Lauf grün.
    if not SYNTH.is_dir():
        pytest.fail("Synthetische Aufnahmen fehlen: erst tools/stt_bench/synth.py ausführen")
    if not katalog.vorhanden(modell.kennung, MODELLE):
        pytest.fail(f"{modell.kennung}: Gewichte fehlen unter {MODELLE}")
    # stt_modell ausdrücklich, damit ein gesetztes MELDI_STT_MODEL den Übergang nicht einschaltet
    einstellungen = Settings(
        _env_file=None, stt_modell=modell.kennung, stt_model_dir=MODELLE, stt_local_files_only=True
    )
    assert not fabrik.uebergang_aktiv(einstellungen)
    e = fabrik.erzeuge(modell.kennung, einstellungen)
    e.load()
    yield modell, e
    # Vor dem nächsten Modell freigeben: Zwei große Modelle zugleich verdrängen unter einem Speicherlimit die
    # per mmap gelesenen Gewichte, die dann bei jedem Schritt neu vom Datenträger kommen.
    e._model = None
    gc.collect()


def test_inhalt_wird_erkannt(engine):
    _, e = engine
    r = e.transcribe_sync((SYNTH / "thorsten_clean" / "in03.wav").read_bytes(), hint_for_field("inhalt", []))
    assert r.text.strip()
    # Inhalt prüfen, nicht nur „nicht leer“: Beschädigte Gewichte lieferten hier schon Text wie „bo ge bo. we .we“.
    assert "Rauchgasvergiftung" in r.text, r.text
    assert r.processing_seconds < 60


def test_stille_ergibt_keinen_text(engine):
    """Gilt auch für Engines ohne Segmente und damit ohne Halluzinationsprüfung (Cohere): Stille bleibt leer."""
    _, e = engine
    dateien = sorted((SYNTH / "leer").glob("*.wav"))
    assert dateien, f"keine Aufnahmen unter {SYNTH / 'leer'}"
    for f in dateien:
        assert e.transcribe_sync(f.read_bytes(), hint_for_field("inhalt", [])).text.strip() == "", f.name
