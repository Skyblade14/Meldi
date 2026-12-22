from types import SimpleNamespace

import pytest

from app.api.deps import eigene_herkunft
from app.config import get_settings


@pytest.mark.parametrize(
    ("adresse", "origin"),
    [
        ("https://meldi.beispiel.org:443", "https://meldi.beispiel.org"),
        ("https://Meldi.Beispiel.org", "https://meldi.beispiel.org"),
        ("http://meldi.beispiel.org", "http://meldi.beispiel.org:80"),
    ],
)
def test_adresse_wird_wie_der_host_verglichen(monkeypatch, adresse, origin):
    monkeypatch.setenv("MELDI_ADRESSE", adresse)
    get_settings.cache_clear()
    assert eigene_herkunft(SimpleNamespace(headers={"origin": origin, "host": "testserver"})) is True


@pytest.mark.parametrize(
    ("origin", "host"),
    [("https://testserver", "testserver:80"), ("http://testserver:0", "testserver"), ("https://testserver", None)],
)
def test_fremder_port_und_fehlender_host_werden_abgelehnt(monkeypatch, origin, host):
    monkeypatch.delenv("MELDI_ADRESSE", raising=False)
    get_settings.cache_clear()
    kopf = {"origin": origin} | ({"host": host} if host else {})
    assert eigene_herkunft(SimpleNamespace(headers=kopf)) is False
