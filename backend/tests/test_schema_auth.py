"""Grenzen des Passworts im Login-Schema."""

import unicodedata

import pytest
from pydantic import ValidationError

from app.schemas.auth import LoginRequest


def _anfrage(passwort: str) -> LoginRequest:
    return LoginRequest(name="A", rolle="elw", funktion="ELW", passwort=passwort)


def test_laenge_zaehlt_wie_beim_setzen_nach_dem_zusammensetzen():
    """Ein erlaubtes langes Passwort, das ein Gerät zerlegt sendet, muss durchkommen."""
    assert _anfrage(unicodedata.normalize("NFD", "ü" * 128)).passwort == "ü" * 128
    with pytest.raises(ValidationError):
        _anfrage(unicodedata.normalize("NFD", "ü" * 129))
