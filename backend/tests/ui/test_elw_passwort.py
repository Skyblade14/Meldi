"""ELW-Zugang per Passwort im Browser. Den Browser-Speicher prüft in jedem Test der `waechter`."""

import pytest
from playwright.sync_api import Locator, Page, expect

from app.config import get_settings
from tests.conftest import code
from tests.ui.conftest import ApiMelder, anmelden, oeffnen, sende_text, zugang_fehlt

pytestmark = pytest.mark.ui

PASSWORT = "Löschzug-Geheim 2026"
FALSCH = "Falsch-Vertraulich 77"
ANMELDEN = {"name": "Anmelden", "exact": True}
OHNE_PASSWORT = "Am ELW-Rechner geht es ohne Passwort: im Startfenster „Im Browser öffnen“ wählen."


def setze(passwort: str = PASSWORT) -> None:
    from app import passwort as elw_passwort  # erst hier, damit jeder Test für sich scheitert

    elw_passwort.setze(get_settings().data_dir, passwort)


def feld(page: Page) -> Locator:
    return page.get_by_test_id("elw-passwort")


def mit_passwort_anmelden(page: Page, passwort: str = PASSWORT, name: str = "Platz Zwei") -> None:
    page.get_by_label("Name").fill(name)
    feld(page).fill(passwort)
    page.get_by_role("button", **ANMELDEN).click()


def test_weiterer_platz_meldet_sich_mit_dem_passwort_an(desktop, server):
    setze()
    page = desktop()
    page.goto("/")
    expect(page.get_by_text(
        "Bitte die Ansicht wählen. Melder und Beobachter brauchen den QR-Code des ELW, das ELW sein Passwort."
    )).to_be_visible()
    page.get_by_role("link", name="ELW").click()

    expect(page.get_by_role("heading", name="ELW – Anmeldung")).to_be_visible()
    expect(zugang_fehlt(page)).to_have_count(0)
    expect(page.get_by_label("ELW-Passwort")).to_have_count(1)
    expect(feld(page)).to_have_attribute("type", "password")
    expect(feld(page)).to_have_attribute("autocomplete", "off")
    expect(page.get_by_text(OHNE_PASSWORT)).to_be_visible()
    expect(page.get_by_label("Funktion")).to_have_value("ELW")

    mit_passwort_anmelden(page)
    expect(page.get_by_role("button", name="Angemeldet")).to_be_visible()
    expect(page.get_by_test_id("verbindung")).to_have_text("● live")
    assert page.request.get("/api/auth/me").json()["rolle"] == "elw"
    ApiMelder(server).sende("Kommt am zweiten Platz an")
    expect(page.get_by_test_id("nachricht-zeile")).to_contain_text("Kommt am zweiten Platz an")
    assert "Geheim" not in page.url


def test_ohne_gesetztes_passwort_sagt_das_formular_wo_man_es_setzt(desktop, waechter):
    waechter.erlaube(r"status of 403 .*/api/auth/login")
    page = desktop()
    page.goto("/elw/")
    expect(feld(page)).to_be_visible()  # das Passwortfeld gibt es auch, solange keines gesetzt ist
    mit_passwort_anmelden(page)
    expect(page.get_by_text("Es ist noch kein ELW-Passwort gesetzt.")).to_be_visible()
    expect(page.get_by_text("»meldi passwort« oder im Startfenster setzen")).to_be_visible()
    expect(feld(page)).to_have_value("")
    expect(page.get_by_label("Name")).to_have_value("Platz Zwei")
    expect(zugang_fehlt(page)).to_have_count(0)


def test_falsches_passwort_leert_nur_das_feld_und_die_sitzung_bleibt(desktop, waechter):
    waechter.erlaube(r"status of 403 .*/api/auth/login")
    setze()
    page = desktop()
    anmelden(page, "melder", "Max Melder", "EA Brand")
    page.goto("/elw/")
    page.get_by_label("Funktion").fill("S2")
    mit_passwort_anmelden(page, FALSCH)

    expect(page.get_by_text("Das ELW-Passwort ist falsch.")).to_be_visible()
    expect(feld(page)).to_have_value("")
    expect(page.get_by_label("Name")).to_have_value("Platz Zwei")
    expect(page.get_by_label("Funktion")).to_have_value("S2")
    expect(zugang_fehlt(page)).to_have_count(0)
    assert page.request.get("/api/auth/me").json()["rolle"] == "melder"

    feld(page).fill(PASSWORT)  # das Formular bleibt benutzbar
    page.get_by_role("button", **ANMELDEN).click()
    expect(page.get_by_role("button", name="Angemeldet")).to_be_visible()
    me = page.request.get("/api/auth/me").json()
    assert (me["rolle"], me["funktion"], me["name"]) == ("elw", "S2", "Platz Zwei")


def test_nach_fuenf_versuchen_meldet_das_formular_die_sperre(desktop, waechter):
    waechter.erlaube(r"status of 429 .*/api/auth/login")
    setze()
    page = desktop()
    page.goto("/elw/")
    daten = {"name": "Rate", "rolle": "elw", "funktion": "ELW", "passwort": FALSCH}
    assert [page.request.post("/api/auth/login", data=daten).status for _ in range(5)] == [403] * 5

    mit_passwort_anmelden(page)
    expect(page.get_by_text("Zu viele Versuche. Bitte in einer Minute erneut versuchen.")).to_be_visible()
    expect(feld(page)).to_have_value("")
    expect(page.get_by_label("Name")).to_have_value("Platz Zwei")
    expect(page.get_by_role("button", name="Abmelden")).to_have_count(0)


def test_zugang_zeigt_keinen_elw_code_und_nennt_den_weg_zum_weiteren_platz(elw_seite):
    elw_seite.get_by_role("button", name="Zugang").click()
    expect(elw_seite.get_by_test_id("zugang-elw-hinweis")).to_have_text(
        "Weiterer ELW-Platz: dort die Startseite von Meldi öffnen, „ELW“ wählen und mit dem ELW-Passwort anmelden."
    )
    expect(elw_seite.locator(".codes img")).to_have_count(2)
    expect(elw_seite.get_by_test_id("zugang-elw")).to_have_count(0)
    expect(elw_seite.get_by_role("button", name="Drucken")).to_have_count(2)
    expect(elw_seite.get_by_role("button", name="Code ersetzen")).to_have_count(2)
    liste = elw_seite.request.get("/api/zugang")
    assert [z["rolle"] for z in liste.json()] == ["melder", "beobachter"]
    assert code("elw") not in liste.text()
    assert code("elw") not in elw_seite.content()
    assert elw_seite.request.get("/api/zugang/elw/qr.svg").status == 403


def test_link_des_startfensters_braucht_kein_passwort(desktop):
    setze()
    page = desktop()
    oeffnen(page, "elw")
    expect(page.get_by_role("heading", name="ELW – Anmeldung")).to_be_visible()
    expect(feld(page)).to_have_count(0)
    page.get_by_label("Name").fill("Erika ELW")
    page.get_by_role("button", **ANMELDEN).click()
    expect(page.get_by_role("button", name="Angemeldet")).to_be_visible()


def test_melder_code_am_elw_fuehrt_zum_passwortfeld(desktop, waechter):
    waechter.erlaube(r"status of 403 .*/api/auth/login")
    setze()
    page = desktop()
    oeffnen(page, "elw", "melder")
    page.get_by_label("Name").fill("Platz Zwei")
    page.get_by_role("button", **ANMELDEN).click()

    expect(page.get_by_text("gilt nicht für diese Ansicht")).to_be_visible()
    expect(zugang_fehlt(page)).to_have_count(0)
    expect(page.get_by_label("Name")).to_have_value("Platz Zwei")
    feld(page).fill(PASSWORT)
    page.get_by_role("button", **ANMELDEN).click()
    expect(page.get_by_role("button", name="Angemeldet")).to_be_visible()
    assert page.request.get("/api/auth/me").json()["rolle"] == "elw"


def test_ungueltiger_code_am_elw_fuehrt_zum_passwortfeld(desktop, waechter):
    waechter.erlaube(r"status of 403 .*/api/auth/funktionen")
    setze()
    page = desktop()
    page.goto("/elw/#z=nicht-mehr-gueltig")
    expect(page.get_by_text("Zugangscode ungültig oder ersetzt")).to_be_visible()
    expect(zugang_fehlt(page)).to_have_count(0)
    mit_passwort_anmelden(page)
    expect(page.get_by_role("button", name="Angemeldet")).to_be_visible()


def test_mit_passwort_angemeldet_geht_nachricht_erfassen_ohne_neue_anmeldung(desktop):
    setze()
    page = desktop()
    page.goto("/elw/")
    mit_passwort_anmelden(page)
    expect(page.get_by_test_id("verbindung")).to_have_text("● live")
    with page.expect_popup() as popup:
        page.get_by_role("link", name="Nachricht erfassen").click()
    seite = popup.value
    expect(seite.locator(".von strong")).to_have_text("ELW")
    expect(seite.get_by_role("button", **ANMELDEN)).to_have_count(0)
    sende_text(seite, "EA Brand", "Vom zweiten Platz erfasst")
    expect(page.get_by_test_id("nachricht-zeile")).to_contain_text("Vom zweiten Platz erfasst")
