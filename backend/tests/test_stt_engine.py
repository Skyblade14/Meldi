"""Basisklasse `Engine` mit einer Test-Engine und die Fabrik. Kein Modell nötig."""

import argparse
import asyncio
import threading
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from app import main
from app.config import Settings
from app.stt import fabrik
from app.stt.audio import SAMPLE_RATE
from app.stt.base import AudioDecodeError, AudioTooLongError, Segment, TranscribeHint
from app.stt.engine import Engine
from app.stt.engines.whisper import FasterWhisperEngine
from tests.test_audio import encode


class TestEngine(Engine):
    __test__ = False

    def __init__(self, **kw) -> None:
        super().__init__("test-modell", **kw)
        self.geladen = 0
        self.gesehen: list[tuple[int, TranscribeHint]] = []
        self.rohtext = "ähm Feuer Feuer"
        self.tor = threading.Event()
        self.tor.set()

    def _lade(self) -> None:
        self.geladen += 1
        self._model = object()

    def _erkenne(self, audio, hint):
        self.tor.wait(5)
        self.gesehen.append((len(audio), hint))
        gut = Segment(0, 1, self.rohtext, -0.2, 0.01)
        schlecht = Segment(1, 2, "Untertitel", -1.5, 0.9)
        return f"{self.rohtext} Untertitel", [gut], [schlecht]


def sekunden(n: float) -> np.ndarray:
    return np.zeros(int(n * SAMPLE_RATE), dtype=np.float32)


def test_laedt_einmal_und_bleibt_bereit():
    e = TestEngine()
    assert not e.ready
    e.load()
    e.load()
    assert e.ready and e.geladen == 1


def test_erkennung_laedt_von_selbst_und_baut_transcript():
    e = TestEngine()
    r = e.transcribe_sync(sekunden(2), TranscribeHint(field="inhalt"))
    assert e.geladen == 1
    assert r.model == "test-modell"
    assert r.audio_seconds == 2.0
    assert r.raw_text.endswith("Untertitel")
    assert [s.text for s in r.dropped_segments] == ["Untertitel"]
    assert r.text == r.text.strip() and "Untertitel" not in r.text


def test_an_feld_entfernt_wiederholungen():
    e = TestEngine()
    e.rohtext = "Einsatzleitung Einsatzleitung Einsatzleitung"
    r = e.transcribe_sync(sekunden(1), TranscribeHint(field="an"))
    assert r.text.lower().count("einsatzleitung") == 1


def test_laengengrenze():
    e = TestEngine(max_audio_seconds=3)
    with pytest.raises(AudioTooLongError):
        e.transcribe_sync(sekunden(4), TranscribeHint(field="inhalt"))
    e.transcribe_sync(sekunden(3), TranscribeHint(field="inhalt"))


def test_dekodierfehler_bei_unlesbaren_bytes():
    with pytest.raises(AudioDecodeError):
        TestEngine().transcribe_sync(b"das ist kein audio", TranscribeHint(field="inhalt"))


def test_bytes_werden_dekodiert():
    e = TestEngine()
    e.transcribe_sync(encode("ogg", "libopus", seconds=1.0), TranscribeHint(field="inhalt"))
    assert abs(e.gesehen[0][0] / SAMPLE_RATE - 1.0) < 0.15


def test_pending_zaehlt_wartende_und_laeuft_nacheinander():
    async def ablauf():
        e = TestEngine()
        e.tor.clear()
        hint = TranscribeHint(field="inhalt")
        aufgaben = [asyncio.create_task(e.transcribe(_wav(), hint)) for _ in range(3)]
        await asyncio.sleep(0)  # pending wird beim Start von transcribe() synchron erhöht
        assert e.pending == 3
        e.tor.set()
        ergebnisse = await asyncio.gather(*aufgaben)
        assert e.pending == 0
        assert len(e.gesehen) == 3
        assert sum(r.queue_seconds > 0 for r in ergebnisse) >= 2  # die hinteren haben gewartet

    asyncio.run(ablauf())


def _wav() -> bytes:
    return encode("ogg", "libopus", seconds=0.5)


# --- Fabrik -------------------------------------------------------------------------------------------------------


def test_fabrik_baut_whisper_mit_gepinnter_revision():
    from app.stt import katalog

    e = fabrik.erzeuge("whisper-turbo", Settings(_env_file=None))
    assert isinstance(e, FasterWhisperEngine)
    eintrag = katalog.finde("whisper-turbo")
    assert e._lade_name == eintrag.repo and e._revision == eintrag.revision
    assert e.model_name == "large-v3-turbo"  # wie vor dem Umbau, sichtbar in Technik, Detail und Audit


def test_fabrik_unbekannte_kennung():
    with pytest.raises(fabrik.ModellNichtVerfuegbar):
        fabrik.erzeuge("gibt-es-nicht", Settings())


def test_uebergang_stt_model_gilt_als_whisper_name_ohne_pin(caplog):
    e = fabrik.erzeuge("whisper-turbo", Settings(_env_file=None, stt_model="/pfad/zum/modell"))
    assert e.model_name == "/pfad/zum/modell" and e._revision is None
    assert "veraltet" in caplog.text


def test_uebergang_gilt_nicht_wenn_stt_modell_ausdruecklich_gesetzt_ist():
    e = fabrik.erzeuge("whisper-turbo", Settings(_env_file=None, stt_model="/pfad", stt_modell="whisper-turbo"))
    assert e._revision is not None


def test_uebergang_aus_der_umgebung(monkeypatch):
    monkeypatch.setenv("MELDI_STT_MODEL", "small")
    assert Settings(_env_file=None).stt_model == "small"
    assert fabrik.erzeuge("whisper-turbo", Settings(_env_file=None)).model_name == "small"
    monkeypatch.setenv("MELDI_STT_MODELL", "whisper-turbo")
    assert fabrik.erzeuge("whisper-turbo", Settings(_env_file=None))._revision is not None


def test_server_startet_ohne_spracherkennung_bei_unbekannter_modell_kennung(db_url, caplog):
    app = main.create_app(Settings(stt_modell="gibt-es-nicht", stt_enabled=True))
    assert app.state.stt is None
    assert app.state.technik.stt_ladefehler is True
    assert "gibt-es-nicht" in caplog.text
    with TestClient(app) as c:
        assert c.get("/api/health").json() == {"ok": True, "stt_bereit": False, "stt_fehler": True, "stt_modell": None}


def test_herunterladen_nutzt_dieselbe_revision_wie_das_laden(monkeypatch, tmp_path):
    from app.stt import katalog

    aufrufe = []
    monkeypatch.setattr(fabrik, "_whisper_herunter", lambda *a: aufrufe.append(a))
    eintrag = katalog.finde("whisper-turbo")
    fabrik.lade_herunter("whisper-turbo", Settings(_env_file=None, stt_model_dir=tmp_path))
    fabrik.lade_herunter("small", Settings(_env_file=None, stt_model_dir=tmp_path))  # eigener Name: ohne Pin wie bisher
    assert aufrufe == [(eintrag.repo, eintrag.revision, tmp_path), ("small", None, tmp_path)]


def test_gewaehltes_modell_stt_modell_gewinnt_vor_dem_uebergang():
    assert fabrik.gewaehltes_modell(Settings(_env_file=None)) == "cohere-2-nano"
    assert fabrik.gewaehltes_modell(Settings(_env_file=None, stt_model="small")) == "small"
    assert fabrik.gewaehltes_modell(Settings(_env_file=None, stt_model="small", stt_modell="whisper-turbo")) == "whisper-turbo"


# --- download-model -----------------------------------------------------------------------------------------------


def _download(monkeypatch, tmp_path, argv=(), **settings):
    from app import cli

    aufrufe = []
    s = Settings(_env_file=None, stt_model_dir=tmp_path, **settings)
    monkeypatch.setattr(cli, "get_settings", lambda: s)
    monkeypatch.setattr(fabrik, "_whisper_herunter", lambda *a: aufrufe.append(a))
    cli.cmd_download_model(argparse.Namespace(models=list(argv)))
    return aufrufe


def test_download_model_beide_variablen_gesetzt_laedt_das_gepinnte_katalogmodell(monkeypatch, tmp_path):
    import huggingface_hub

    from app.stt import katalog

    aufrufe = []

    def snapshot_download(repo, *, revision, cache_dir, **kw):
        aufrufe.append((repo, revision, Path(cache_dir)))
        raise ConnectionError("im Test ohne Netz")

    monkeypatch.setattr(huggingface_hub, "snapshot_download", snapshot_download)
    monkeypatch.setattr(huggingface_hub.constants, "HF_HUB_OFFLINE", True)  # laden() setzt es um, Test stellt es zurück
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    monkeypatch.setenv("HF_HUB_DISABLE_TELEMETRY", "1")
    with pytest.raises(SystemExit, match="im Test ohne Netz"):
        _download(monkeypatch, tmp_path, stt_model="small", stt_modell="whisper-turbo")
    eintrag = katalog.finde("whisper-turbo")
    assert aufrufe == [(eintrag.repo, eintrag.revision, tmp_path)]


def test_download_model_lokaler_pfad_laedt_nichts(monkeypatch, tmp_path, capsys):
    ordner = tmp_path / "eigenes-modell"
    ordner.mkdir()
    assert _download(monkeypatch, tmp_path, stt_model=str(ordner)) == []
    assert "lokal" in capsys.readouterr().out.lower()


def test_download_model_fehler_ist_eine_meldung_kein_traceback(monkeypatch, tmp_path, capsys):
    def fehler(*a):
        raise ValueError("kaputt")

    from app import cli

    monkeypatch.setattr(cli, "get_settings", lambda: Settings(_env_file=None, stt_model_dir=tmp_path))
    monkeypatch.setattr(fabrik, "_whisper_herunter", fehler)
    with pytest.raises(SystemExit) as exc:
        cli.cmd_download_model(argparse.Namespace(models=["small"]))
    assert exc.value.code not in (0, None) and isinstance(exc.value.code, (int, str))
    assert "Traceback" not in capsys.readouterr().err
