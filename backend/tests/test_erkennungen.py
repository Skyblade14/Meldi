"""Plätze für wartende Erkennungen: insgesamt und je Anmeldung begrenzt."""

import pytest

from app.services.erkennungen import MAX_GESAMT, MAX_JE_ANMELDUNG, Erkennungen, WarteschlangeVoll


def abgelehnt(erkennungen: Erkennungen, anmeldung_id: int) -> bool:
    try:
        with erkennungen.belege(anmeldung_id):
            return False
    except WarteschlangeVoll:
        return True


def test_vorgaben():
    assert (MAX_GESAMT, MAX_JE_ANMELDUNG) == (12, 3)


def test_je_anmeldung_begrenzt_andere_kommen_durch():
    erkennungen = Erkennungen(gesamt=10, je_anmeldung=2)
    with erkennungen.belege(1), erkennungen.belege(1):
        assert abgelehnt(erkennungen, 1)
        assert not abgelehnt(erkennungen, 2)
    assert not abgelehnt(erkennungen, 1)


def test_insgesamt_begrenzt():
    erkennungen = Erkennungen(gesamt=2, je_anmeldung=2)
    with erkennungen.belege(1), erkennungen.belege(2):
        assert abgelehnt(erkennungen, 3)
    assert not abgelehnt(erkennungen, 3)


def test_nach_einer_ausnahme_ist_der_platz_frei():
    erkennungen = Erkennungen(gesamt=1, je_anmeldung=1)
    for _ in range(3):
        with pytest.raises(RuntimeError), erkennungen.belege(1):
            raise RuntimeError("kaputt")
    assert not abgelehnt(erkennungen, 1)


def test_ein_abgelehnter_versuch_belegt_keinen_platz():
    erkennungen = Erkennungen(gesamt=3, je_anmeldung=1)
    with erkennungen.belege(1):
        for _ in range(5):
            assert abgelehnt(erkennungen, 1)
        with erkennungen.belege(2), erkennungen.belege(3):
            assert abgelehnt(erkennungen, 4)
    with erkennungen.belege(1), erkennungen.belege(2), erkennungen.belege(3):
        assert abgelehnt(erkennungen, 4)
