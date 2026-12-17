import pytest
from playwright.sync_api import expect

from app.services import ablage
from tests.ui.conftest import anmelden

pytestmark = pytest.mark.ui


def punkt(page):
    return page.get_by_test_id("technik-punkt")


def jetzt_pruefen(page):
    page.get_by_test_id("technik-jetzt-pruefen").click()


def test_technik_gruen_dann_ablage_kaputt_und_wieder_gruen(viel_platz, elw_seite, waechter, monkeypatch):
    """Alles ohne Warten auf den 15-s-Takt: „Jetzt prüfen“ fragt frisch. /api/technik antwortet auch bei Rot mit 200."""
    elw_seite.get_by_test_id("technik-knopf").click()
    panel = elw_seite.get_by_test_id("technik-panel")
    expect(panel).to_be_visible()
    expect(elw_seite.get_by_test_id("technik-zeile-spracherkennung")).to_contain_text("bereit")
    expect(elw_seite.get_by_test_id("technik-zeile-ablage")).to_contain_text("Beschreibbar: ja")
    expect(punkt(elw_seite)).to_have_class("ampel ok")
    expect(elw_seite.get_by_test_id("technik-leiste")).to_have_count(0)

    def kaputt(*_a, **_kw):
        raise PermissionError("NAS weg")

    echt = ablage.pruefe_schreibbar
    monkeypatch.setattr(ablage, "pruefe_schreibbar", kaputt)
    jetzt_pruefen(elw_seite)
    expect(punkt(elw_seite)).to_have_class("ampel fehler")
    leiste = elw_seite.get_by_test_id("technik-leiste")
    expect(leiste).to_have_attribute("role", "alert")
    expect(leiste).to_contain_text("Einsatzablage nicht beschreibbar")
    expect(elw_seite.get_by_test_id("technik-zeile-ablage")).to_contain_text("Beschreibbar: nein")

    panel.get_by_role("button", name="Schließen").click()
    expect(panel).to_have_count(0)
    expect(leiste).to_be_visible()
    elw_seite.get_by_test_id("technik-details").click()
    expect(panel).to_be_visible()

    monkeypatch.setattr(ablage, "pruefe_schreibbar", echt)  # nicht undo(): `viel_platz` soll bleiben
    jetzt_pruefen(elw_seite)
    expect(punkt(elw_seite)).to_have_class("ampel ok")
    expect(elw_seite.get_by_test_id("technik-leiste")).to_have_count(0)
    expect(elw_seite.get_by_test_id("technik-zeile-ablage")).to_contain_text("Beschreibbar: ja")


def test_melder_und_beobachter_haben_keinen_technik_knopf(melder_seite, beobachter_seite):
    for seite in (melder_seite, beobachter_seite):
        expect(seite.get_by_role("button", name="Abmelden")).to_be_visible()
        expect(seite.get_by_test_id("technik-knopf")).to_have_count(0)
        expect(seite.get_by_role("button", name="Technik")).to_have_count(0)
