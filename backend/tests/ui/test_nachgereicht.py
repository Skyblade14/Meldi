from datetime import UTC, datetime, timedelta

import pytest
from playwright.sync_api import expect

pytestmark = pytest.mark.ui


def nachgereicht(minuten: int = 20) -> dict:
    """Wie ein Handy, das vor `minuten` Minuten abgesendet hat und erst jetzt wieder Verbindung hat."""
    jetzt = datetime.now(UTC)
    return {
        "abgesendet_at": (jetzt - timedelta(minutes=minuten)).isoformat(),
        "uhr_handy": jetzt.isoformat(),
        "eingabe": {"inhalt": {"art": "sprache", "rohtext": "feuer im keller", "modell": "m", "geprueft": False}},
    }


def test_elw_kennzeichnet_nachgereichte_nachrichten(elw_seite, api_melder):
    api_melder.sende("Gleich angekommen")
    api_melder.sende("Im Funkloch gesammelt", **nachgereicht())
    zeilen = elw_seite.get_by_test_id("nachricht-zeile")
    expect(zeilen).to_have_count(2)
    expect(zeilen.first).to_contain_text("Im Funkloch gesammelt")  # nach lfd. Nr., die nachgereichte steht oben
    expect(zeilen.first.get_by_test_id("nachgereicht")).to_have_text("nachgereicht")
    expect(zeilen.nth(1).get_by_test_id("nachgereicht")).to_have_count(0)

    zeilen.first.click()
    detail = elw_seite.locator(".detail")
    expect(detail.get_by_test_id("nachgereicht-detail")).to_contain_text("(Handy, ohne Verbindung)")
    expect(detail.get_by_test_id("nicht-geprueft-inhalt")).to_have_text(
        "Text automatisch erkannt, vom Melder nicht geprüft"
    )
    zeilen.nth(1).click()
    expect(detail.get_by_test_id("nachgereicht-detail")).to_have_count(0)
    expect(detail.get_by_test_id("nicht-geprueft-inhalt")).to_have_count(0)


def test_beobachter_kennzeichnet_nachgereichte_nachrichten(beobachter_seite, api_melder):
    api_melder.sende("Im Funkloch gesammelt", **nachgereicht())
    karte = beobachter_seite.get_by_test_id("nachricht-karte")
    expect(karte.get_by_test_id("nachgereicht")).to_have_text("nachgereicht")
    karte.click()
    expect(beobachter_seite.get_by_test_id("nachgereicht-detail")).to_be_visible()
    expect(beobachter_seite.get_by_test_id("nicht-geprueft-inhalt")).to_be_visible()
