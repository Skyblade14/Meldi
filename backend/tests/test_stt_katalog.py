"""Der Modellkatalog: jeder Eintrag ist nachprüfbar gepinnt."""

import re

import pytest

from app.stt import katalog

EINTRAEGE = pytest.mark.parametrize("eintrag", katalog.KATALOG, ids=lambda m: m.kennung)


def test_kennungen_sind_eindeutig():
    kennungen = [m.kennung for m in katalog.KATALOG]
    assert len(kennungen) == len(set(kennungen))


def test_vorgabe_ist_whisper_turbo_und_im_katalog():
    assert katalog.VORGABE == "whisper-turbo"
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


def test_vorhanden_prueft_den_gepinnten_snapshot(tmp_path):
    eintrag = katalog.finde("whisper-turbo")
    assert not katalog.vorhanden("whisper-turbo", tmp_path)
    snapshot = tmp_path / "models--mobiuslabsgmbh--faster-whisper-large-v3-turbo" / "snapshots" / eintrag.revision
    snapshot.mkdir(parents=True)
    (snapshot / "model.bin").write_bytes(b"x")
    assert katalog.vorhanden("whisper-turbo", tmp_path)
    assert not katalog.vorhanden("gibt-es-nicht", tmp_path)
