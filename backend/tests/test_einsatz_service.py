"""Ein offener Neuaufbau der Ablage geht nicht verloren, sonst fehlten auf der NAS still Nachrichten."""

import pytest

from app.config import get_settings
from app.services import einsatz_service
from app.starter import ordner, serverstand


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("MELDI_DATA_DIR", str(tmp_path))
    get_settings.cache_clear()
    yield tmp_path
    get_settings.cache_clear()


def _im_neuen_ordner(data_dir) -> str:
    a = einsatz_service.anlegen("Brand A", lokal=True)
    akte = ordner.bekannter_einsatz(data_dir, a).ordner
    (akte / ordner.KENNUNGSDATEI).unlink()
    akte.rmdir()
    einsatz_service.fortsetzen(a, neuer_ordner=True, lokal=True)
    assert serverstand.lese(data_dir) == serverstand.Serverstand(a, True)
    return a


@pytest.mark.parametrize("dazwischen", [False, True], ids=["direkt", "nach-einem-anderen-einsatz"])
def test_fortsetzen_wiederholt_einen_gescheiterten_neuaufbau(data_dir, dazwischen):
    a = _im_neuen_ordner(data_dir)
    if dazwischen:
        einsatz_service.anlegen("Brand B", lokal=True)
        assert serverstand.lese(data_dir).neu_aufbauen is False
    einsatz_service.fortsetzen(a, neuer_ordner=False, lokal=False)
    assert serverstand.lese(data_dir) == serverstand.Serverstand(a, True)


def test_nach_gelungenem_neuaufbau_geht_es_normal_weiter(data_dir):
    a = _im_neuen_ordner(data_dir)
    ordner.neuaufbau_erledigt(data_dir, a)
    einsatz_service.fortsetzen(a, neuer_ordner=False, lokal=False)
    assert serverstand.lese(data_dir) == serverstand.Serverstand(a, False)
