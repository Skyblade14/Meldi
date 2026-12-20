"""Cohere-Engine und ihre Katalogeinträge ohne echtes torch: torch und transformers sind hier Attrappen."""

import contextlib
import logging
import sys
import types

import numpy as np
import pytest
from fastapi.testclient import TestClient

from app import main
from app.config import Settings
from app.stt import fabrik, katalog
from app.stt.base import TranscribeHint
from app.stt.engines import cohere
from app.stt.engines.cohere import CohereEngine, waehle_datentyp

COHERE = [m for m in katalog.KATALOG if m.engine == "cohere"]


def fake_torch(*, merkmale=("avx512_bf16",), abfrage_fehlt=False):
    def get_capabilities():
        if abfrage_fehlt:
            raise RuntimeError("keine Abfrage")
        return {"avx2": True, **dict.fromkeys(merkmale, True)}

    t = types.ModuleType("torch")
    t.bfloat16, t.float32 = "torch.bfloat16", "torch.float32"
    t.cpu = types.SimpleNamespace(get_capabilities=get_capabilities)
    t.cuda = types.SimpleNamespace(is_available=lambda: False)
    t.threads = []
    t.set_num_threads = t.threads.append
    t.inference_mode = contextlib.nullcontext
    return t


class FakeProzessor:
    aufrufe: list = []

    @classmethod
    def from_pretrained(cls, repo, **kw):
        cls.aufrufe.append((repo, kw))
        return cls()

    def apply_transcription_request(self, audio, language):
        assert language == "de"
        return FakeEingabe()

    def decode(self, ausgabe, skip_special_tokens, audio_chunk_index):
        assert skip_special_tokens and audio_chunk_index == [0]
        return [ausgabe]


class FakeEingabe(dict):
    def __init__(self):
        super().__init__(audio_chunk_index=[0])

    def to(self, device, dtype):
        return self


class FakeModell:
    aufrufe: list = []
    text = " Zwei Trupps vor. "

    @classmethod
    def from_pretrained(cls, repo, **kw):
        cls.aufrufe.append((repo, kw))
        return cls()

    device, dtype = "cpu", "torch.float32"

    def eval(self):
        return self

    def generate(self, **kw):
        assert kw["max_new_tokens"] == cohere.MAX_NEUE_TOKENS
        return self.text


@pytest.fixture
def fake_module(monkeypatch):
    torch = fake_torch()
    transformers = types.ModuleType("transformers")
    transformers.AutoProcessor, transformers.AutoModelForSpeechSeq2Seq = FakeProzessor, FakeModell
    monkeypatch.setitem(sys.modules, "torch", torch)
    monkeypatch.setitem(sys.modules, "transformers", transformers)
    FakeProzessor.aufrufe, FakeModell.aufrufe = [], []
    return torch


# --- Katalog -------------------------------------------------------------------------------------------------------


def test_katalog_hat_beide_cohere_modelle_mit_extra_und_ohne_prompt():
    assert [m.kennung for m in COHERE] == ["cohere-2", "cohere-2-nano"]
    for m in COHERE:
        assert m.extra == "cohere" and m.repo.startswith("CohereLabs/cohere-transcribe-2.0")
        assert not m.faehigkeiten.prompt and not m.faehigkeiten.hotwords and not m.faehigkeiten.segmente
        assert list(m.sha256) == ["model.safetensors"]


def test_katalog_pins_sind_die_gemessenen_revisionen():
    assert katalog.finde("cohere-2").revision == "e7a14c47621a0b2f905fe22e42f601ac0e218201"
    assert katalog.finde("cohere-2-nano").revision == "d99838e261282b5198596c33d7a106ca66230ff0"


# --- Datentyp ------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("torch", "erwartet", "grund"),
    [
        (fake_torch(merkmale=("avx512_bf16",)), "torch.bfloat16", "avx512_bf16"),
        (fake_torch(merkmale=("amx_bf16",)), "torch.bfloat16", "amx_bf16"),
        (fake_torch(merkmale=("avx2", "avx_vnni_int8")), "torch.float32", "ohne natives bf16"),
        (fake_torch(merkmale=()), "torch.float32", "ohne natives bf16"),
        (fake_torch(abfrage_fehlt=True), "torch.float32", "nicht möglich"),
    ],
)
def test_datentyp_bf16_nur_bei_nativem_support(torch, erwartet, grund):
    dtype, text = waehle_datentyp(torch)
    assert dtype == erwartet and grund in text


def test_datentyp_ausdrueckliche_wahl_gilt_immer():
    assert waehle_datentyp(fake_torch(merkmale=()), "bfloat16")[0] == "torch.bfloat16"
    assert waehle_datentyp(fake_torch(), "float32")[0] == "torch.float32"


def test_datentyp_int8_gilt_nicht_fuer_cohere(caplog):
    with caplog.at_level(logging.WARNING):
        assert waehle_datentyp(fake_torch(merkmale=()), "int8")[0] == "torch.float32"
    assert "int8" in caplog.text


# --- Engine --------------------------------------------------------------------------------------------------------


def _engine(**kw):
    m = katalog.finde("cohere-2-nano")
    return CohereEngine(m.repo, revision=m.revision, **kw)


def test_engine_laedt_gepinnt_und_nur_lokal(fake_module, tmp_path, caplog):
    e = _engine(download_root=tmp_path, cpu_threads=6)
    with caplog.at_level(logging.INFO):
        e.load()
    assert e.ready and fake_module.threads == [6]
    for repo, kw in FakeProzessor.aufrufe + FakeModell.aufrufe:
        assert repo == "CohereLabs/cohere-transcribe-2.0-nano"
        assert kw["revision"] == "d99838e261282b5198596c33d7a106ca66230ff0"
        assert kw["local_files_only"] is True and kw["cache_dir"] == str(tmp_path)
    assert FakeModell.aufrufe[0][1]["attn_implementation"] == "eager"
    assert FakeModell.aufrufe[0][1]["dtype"] == "torch.bfloat16"
    assert "bfloat16" in caplog.text and "nativ" in caplog.text  # Wahl und Grund stehen im Log


def test_engine_erkennt_und_ignoriert_prompt(fake_module):
    e = _engine()
    r = e.transcribe_sync(np.zeros(16000, dtype=np.float32), TranscribeHint(field="an", prompt="RTW", hotwords="RTW"))
    assert r.text == "Zwei Trupps vor." and r.model.startswith("CohereLabs/cohere-transcribe-2.0-nano@d99838e")
    assert len(r.segments) == 1 and r.dropped_segments == []


def test_engine_stille_ohne_text_hat_keine_segmente(fake_module, monkeypatch):
    monkeypatch.setattr(FakeModell, "text", "  ")
    r = _engine().transcribe_sync(np.zeros(16000, dtype=np.float32), TranscribeHint(field="inhalt"))
    assert r.text == "" and r.segments == []


def test_modul_importiert_torch_nicht_beim_import():
    assert "torch" not in vars(cohere) and "transformers" not in vars(cohere)


# --- Fabrik --------------------------------------------------------------------------------------------------------


@pytest.fixture
def mit_extra(monkeypatch):
    monkeypatch.setattr(fabrik, "cohere_extra_vorhanden", lambda: True)


def test_fabrik_baut_cohere_mit_katalog_revision(mit_extra, tmp_path):
    e = fabrik.erzeuge("cohere-2", Settings(_env_file=None, stt_model_dir=tmp_path, stt_cpu_threads=4))
    assert isinstance(e, CohereEngine)
    assert e._repo == "CohereLabs/cohere-transcribe-2.0" and e._revision == katalog.finde("cohere-2").revision
    assert e._compute_type is None and e._download_root == tmp_path and e._cpu_threads == 4


def test_fabrik_compute_type_nur_wenn_ausdruecklich_gesetzt(mit_extra):
    assert fabrik.erzeuge("cohere-2-nano", Settings(_env_file=None, stt_compute_type="float32"))._compute_type == "float32"


def test_compute_type_aus_der_umgebung_gilt_als_ausdrueckliche_wahl(mit_extra, monkeypatch):
    monkeypatch.setenv("MELDI_STT_COMPUTE_TYPE", "float32")
    e = fabrik.erzeuge("cohere-2-nano", Settings(_env_file=None))
    assert e._compute_type == "float32"
    assert waehle_datentyp(fake_torch(), e._compute_type) == ("torch.float32", "ausdrücklich gewählt")


def test_fabrik_ohne_extra_ist_ein_ladefehler(monkeypatch):
    monkeypatch.setattr(fabrik, "cohere_extra_vorhanden", lambda: False)
    with pytest.raises(fabrik.ModellNichtVerfuegbar, match="--extra cohere"):
        fabrik.erzeuge("cohere-2", Settings(_env_file=None))


def test_server_startet_ohne_extra_ohne_spracherkennung(db_url, monkeypatch, caplog):
    monkeypatch.setattr(fabrik, "cohere_extra_vorhanden", lambda: False)
    app = main.create_app(Settings(_env_file=None, stt_modell="cohere-2-nano", stt_enabled=True))
    assert app.state.stt is None and app.state.technik.stt_ladefehler is True
    assert "cohere" in caplog.text
    with TestClient(app) as c:
        assert c.get("/api/health").json() == {"ok": True, "stt_bereit": False, "stt_fehler": True, "stt_modell": None}


def test_extra_vorhanden_ohne_import(monkeypatch):
    monkeypatch.setattr(cohere.importlib.util, "find_spec", lambda name: None if name == "torch" else object())
    assert cohere.extra_vorhanden() is False
    monkeypatch.setattr(cohere.importlib.util, "find_spec", lambda name: object())
    assert cohere.extra_vorhanden() is True
