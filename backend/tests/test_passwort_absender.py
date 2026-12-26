"""Anmeldung mit dem ELW-Passwort, wenn der Server die Absenderadresse nicht kennt."""

from fastapi.testclient import TestClient

from app import passwort
from app.config import get_settings


def test_ohne_absenderadresse_gilt_dieselbe_sperre(app):
    passwort.setze(get_settings().data_dir, "Löschzug-Geheim 2026")
    daten = {"name": "Platz Zwei", "rolle": "elw", "funktion": "ELW", "passwort": "Falsch-Vertraulich 77"}
    with TestClient(app, client=None) as c:
        antworten = [c.post("/api/auth/login", json=daten).status_code for _ in range(6)]
    assert antworten == [403] * 5 + [429]
    assert not app.state.passwort_bremse.versuch("unbekannt")
