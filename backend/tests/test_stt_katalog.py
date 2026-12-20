"""Der Modellkatalog: jeder Eintrag ist nachprüfbar gepinnt."""

import re

import pytest

from app.stt import katalog

EINTRAEGE = pytest.mark.parametrize("eintrag", katalog.KATALOG, ids=lambda m: m.kennung)


def test_kennungen_sind_eindeutig():
    kennungen = [m.kennung for m in katalog.KATALOG]
    assert len(kennungen) == len(set(kennungen))


def test_vorgabe_ist_whisper_turbo_und_im_katalog():
    assert katalog.VORGABE == "cohere-2-nano"  # geplant seit dem Startfenster mit Download (Plan, Entscheidung 19.12.)
    assert katalog.finde(katalog.VORGABE) is not None


def test_unbekannte_kennung_gibt_none():
    assert katalog.finde("gibt-es-nicht") is None


@EINTRAEGE
def test_eintrag_ist_gepinnt_und_vollstaendig(eintrag):
    assert re.fullmatch(r"[0-9a-f]{40}", eintrag.revision)
    assert eintrag.sha256
    assert all(re.fullmatch(r"[0-9a-f]{64}", h) for h in eintrag.sha256.values())
    assert eintrag.engine and eintrag.repo and eintrag.anzeigename and eintrag.beschreibung
    assert eintrag.download_mb > 0 and eintrag.ram_mb > 0
    assert eintrag.allow_patterns
    assert all(datei in eintrag.allow_patterns for datei in eintrag.sha256)


def _snapshot(tmp_path, kennung):
    eintrag = katalog.finde(kennung)
    return tmp_path / ("models--" + eintrag.repo.replace("/", "--")) / "snapshots" / eintrag.revision, eintrag


def _fuelle(snapshot, eintrag, *, ohne=()):
    for muster in eintrag.allow_patterns:
        if muster in ohne:
            continue
        datei = snapshot / muster.replace("*", "x")
        datei.parent.mkdir(parents=True, exist_ok=True)
        datei.write_bytes(b"x")


def test_vorhanden_prueft_den_gepinnten_snapshot(tmp_path):
    snapshot, eintrag = _snapshot(tmp_path, "whisper-turbo")
    assert not katalog.vorhanden("whisper-turbo", tmp_path)
    snapshot.mkdir(parents=True)
    (snapshot / "model.bin").write_bytes(b"x")
    assert not katalog.vorhanden("whisper-turbo", tmp_path)  # Nebendateien fehlen noch
    (snapshot / "config.json").write_bytes(b"x")
    (snapshot / "preprocessor_config.json").write_bytes(b"x")
    (snapshot / "tokenizer.json").write_bytes(b"x")
    assert katalog.vorhanden("whisper-turbo", tmp_path)
    assert not katalog.vorhanden("gibt-es-nicht", tmp_path)


def test_vorhanden_verlangt_alle_nicht_globbenden_dateien(tmp_path):
    snapshot, eintrag = _snapshot(tmp_path, "cohere-2-nano")
    _fuelle(snapshot, eintrag)
    assert katalog.vorhanden("cohere-2-nano", tmp_path)
    (snapshot / "tokenizer.json").unlink()
    assert not katalog.vorhanden("cohere-2-nano", tmp_path)


def test_vorhanden_verlangt_gefuellten_verzeichnis_glob(tmp_path):
    snapshot, eintrag = _snapshot(tmp_path, "cohere-2-nano")
    _fuelle(snapshot, eintrag, ohne=("alignment_tokenizer/*",))
    assert not katalog.vorhanden("cohere-2-nano", tmp_path)  # Ordner fehlt
    (snapshot / "alignment_tokenizer").mkdir()
    assert not katalog.vorhanden("cohere-2-nano", tmp_path)  # Ordner leer
    (snapshot / "alignment_tokenizer" / "tokenizer.json").write_bytes(b"x")
    assert katalog.vorhanden("cohere-2-nano", tmp_path)


def test_ausdrueckliches_stt_modell_schaltet_den_uebergang_nicht_ein(monkeypatch):
    from app.config import Settings
    from app.stt import fabrik

    monkeypatch.setenv("MELDI_STT_MODEL", "large-v3-turbo")
    assert fabrik.uebergang_aktiv(Settings(_env_file=None))
    assert not fabrik.uebergang_aktiv(Settings(_env_file=None, stt_modell="cohere-2-nano"))
