"""ELW-Rechner über http://localhost:<port> ohne HTTPS und die Zertifikatsseite für Handys (docs/plan-verbindung.md).

`localhost` gilt im Browser als sicherer Kontext: `Secure`-Cookies und Mikrofon funktionieren ohne Zertifikat. Der
UI-Server lauscht auf 127.0.0.1, `localhost` löst darauf auf.
"""

import hashlib
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization
from playwright.sync_api import expect

from app.config import get_settings
from tests.ui.conftest import anmelden, sende_text

pytestmark = pytest.mark.ui


@pytest.fixture
def server(server, monkeypatch):
    """Wie am ELW-Rechner: Adresse mit `localhost` statt 127.0.0.1 und, wie im Betrieb, `Secure`-Cookies."""
    monkeypatch.setenv("MELDI_COOKIE_SECURE", "true")
    get_settings.cache_clear()
    assert get_settings().cookie_secure
    server.url = f"http://localhost:{server.port}"  # vor `waechter` und `desktop`, die daraus Adresse und Ursprung bilden
    return server


def test_elw_ueber_localhost_mit_secure_cookie_und_websocket(server, desktop, handy):
    elw = desktop()
    anmelden(elw, "elw", "Erika ELW")
    expect(elw.get_by_test_id("verbindung")).to_have_text("● live")
    assert elw.url.startswith(f"http://localhost:{server.port}/elw/")

    cookies = elw.context.cookies()
    assert cookies and all(c["secure"] and c["httpOnly"] for c in cookies)

    # Die Nachricht eines Melders erreicht die ELW-Ansicht über den WebSocket, ohne dass sie neu lädt
    melder = handy()
    anmelden(melder, "melder", "Max Melder", "EA Brand")
    sende_text(melder, "Einsatzleitung", "Lage stabil")
    zeile = elw.get_by_test_id("nachricht-zeile")
    expect(zeile).to_have_count(1)
    expect(zeile).to_contain_text("Lage stabil")

    # Das Cookie hält die Anmeldung auch nach dem Neuladen
    elw.reload()
    expect(elw.get_by_role("button", name="Abmelden")).to_be_visible()
    expect(elw.get_by_test_id("verbindung")).to_have_text("● live")
    expect(elw.get_by_test_id("nachricht-zeile")).to_have_count(1)


def test_zertifikatsseite_im_browser(ca_root, handy):
    """Ohne Anmeldung, nur Inline-Style: Der Wächter meldet jede CSP-Verletzung und jede externe Anfrage."""
    pfad, zertifikat = ca_root
    digest = hashlib.sha256(zertifikat.public_bytes(serialization.Encoding.DER)).hexdigest().upper()
    erwartet = ":".join(digest[i : i + 2] for i in range(0, 64, 2))
    page = handy()
    page.goto("/zertifikat")
    expect(page.get_by_role("heading", name="Meldi-Zertifikat installieren")).to_be_visible()
    expect(page.get_by_test_id("fingerabdruck")).to_have_text(erwartet)
    knopf = page.get_by_role("link", name="Zertifikat laden")
    expect(knopf).to_have_attribute("href", "/zertifikat/meldi-root.crt")
    with page.expect_download() as download:
        knopf.click()
    assert download.value.suggested_filename == "meldi-root.crt"
    assert Path(download.value.path()).read_bytes() == pfad.read_bytes()
