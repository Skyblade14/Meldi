"""Zugang per QR-Code im Browser. Ablauf der Sitzung mit Neuanmeldung ohne neuen Scan: test_melden.py."""


import pytest
from playwright.sync_api import Locator, Page, expect

from app.config import get_settings
from tests.conftest import code, login_daten
from tests.test_rechte import FREMDE_ABLEHNUNG
from tests.ui.conftest import anmelden, oeffnen, sende_text, zugang_fehlt

pytestmark = pytest.mark.ui

ANMELDEN = {"name": "Anmelden", "exact": True}


def qr_geladen(page: Page, selektor: str) -> None:
    page.wait_for_function(
        "(s) => [...document.querySelectorAll(s)].every((img) => img.complete && img.naturalWidth > 0)", arg=selektor
    )


def test_qr_link_fuehrt_zur_anmeldung_und_verschwindet_aus_der_adresse(handy, elw_seite, server):
    page = handy()
    page.goto(f"/melder/#z={code('melder')}")
    expect(page).to_have_url(server.url + "/melder/")  # sofort, noch vor der Anmeldung
    page.get_by_label("Name").fill("Quentin QR")
    page.get_by_role("button", name="EA Brand").click()  # Funktionen kommen mit dem Code, ohne Sitzung
    page.get_by_role("button", **ANMELDEN).click()
    sende_text(page, "Einsatzleitung", "Über den QR-Code")
    expect(elw_seite.get_by_test_id("nachricht-zeile")).to_contain_text("Über den QR-Code")


def test_ohne_code_kein_formular(handy):
    page = handy()
    page.goto("/melder/")
    expect(zugang_fehlt(page)).to_contain_text("Bitte den QR-Code im ELW scannen")
    expect(page.get_by_role("button", **ANMELDEN)).to_have_count(0)


def test_zweiter_scan_bei_offener_seite(handy, server):
    page = handy()
    page.goto("/melder/")
    expect(zugang_fehlt(page)).to_be_visible()
    page.goto(f"/melder/#z={code('melder')}")  # gleicher Pfad: Nur das Fragment ändert sich, kein Neuladen
    expect(page).to_have_url(server.url + "/melder/")
    expect(page.get_by_role("button", **ANMELDEN)).to_be_visible()


def test_elw_ersetzt_den_melder_code(melder_seite, elw_seite, handy, waechter):
    waechter.erwarte_puffer()  # der Entwurf im Formular bleibt im Puffer
    waechter.erlaube(r"status of 401 ")
    waechter.erlaube(r"status of 403 .*/api/auth/funktionen")
    alt = code("melder")
    elw_seite.get_by_role("button", name="Zugang").click()
    bereich = elw_seite.get_by_test_id("zugang-melder")
    qr_geladen(elw_seite, ".codes img")
    bild_vorher = bereich.get_by_role("img").get_attribute("src")
    bereich.get_by_role("button", name="Code ersetzen").click()
    expect(bereich).to_contain_text("werden abgemeldet")
    bereich.get_by_role("button", name="Jetzt ersetzen").click()
    expect(bereich.get_by_role("button", name="Code ersetzen")).to_be_visible()
    expect(bereich.get_by_role("img")).not_to_have_attribute("src", bild_vorher)
    qr_geladen(elw_seite, ".codes img")
    assert code("melder") != alt
    expect(elw_seite.get_by_role("button", name="Abmelden")).to_be_visible()  # das ELW selbst bleibt angemeldet

    # Das Melder-Handy merkt es bei der nächsten Anfrage. Der alte Code im Speicher hilft nicht mehr, und das
    # Handy sagt es, bevor jemand den Namen tippt.
    sende_text_ohne_erfolg(melder_seite)
    expect(zugang_fehlt(melder_seite)).to_contain_text("ungültig oder ersetzt")
    expect(melder_seite.get_by_role("button", **ANMELDEN)).to_have_count(0)

    # Der alte Link geht nicht mehr, der neue schon
    page = handy()
    page.goto(f"/melder/#z={alt}")
    expect(zugang_fehlt(page)).to_contain_text("ungültig oder ersetzt")
    anmelden(page, "melder", "Neuer Link", "EA Brand")


def test_fremde_seite_derselben_domain_ersetzt_keinen_code(new_context, server):
    """Anderer Port desselben Hosts: Für das Cookie dieselbe Seite, für Meldi eine fremde.

    Ohne `waechter`, er meldet die fremde Adresse als Verstoß, und eine Meldi-Seite ist nicht beteiligt.
    """
    melder = new_context()
    assert melder.request.post(server.url + "/api/auth/login", data=login_daten("Max Melder", "melder", "EA Brand")).ok
    context = new_context()
    assert context.request.post(server.url + "/api/auth/login", data=login_daten("Erika ELW", "elw", "ELW")).ok
    alt = {rolle: code(rolle) for rolle in ("melder", "beobachter", "elw")}

    formular = f'<form method="post" action="{server.url}/api/zugang/melder/ersetzen"><button>Weiter</button></form>'
    page = context.new_page()
    page.route("http://127.0.0.1:9/**", lambda r: r.fulfill(content_type="text/html", body=formular))
    page.goto("http://127.0.0.1:9/")
    with page.expect_navigation() as navigation:
        page.get_by_role("button", name="Weiter").click()
    antwort = navigation.value

    # Sonst prüfte der Test nichts: Das Cookie des ELW ging wirklich mit
    assert "meldi_session=" in antwort.request.all_headers().get("cookie", "")
    assert antwort.status == 403
    assert antwort.json() == {"detail": FREMDE_ABLEHNUNG}
    assert {rolle: code(rolle) for rolle in alt} == alt
    assert melder.request.get(server.url + "/api/auth/me").status == 200


def sende_text_ohne_erfolg(page: Page) -> None:
    page.get_by_label("An", exact=True).fill("ELW")
    page.get_by_label("Inhalt", exact=True).fill("Nach dem Ersetzen")
    page.get_by_role("button", name="Absenden").click()


def test_elw_zeigt_melder_und_beobachter_code(elw_seite):
    elw_seite.get_by_role("button", name="Zugang").click()
    for rolle in ("melder", "beobachter"):
        expect(elw_seite.get_by_test_id(f"zugang-{rolle}").get_by_role("img")).to_be_visible()
    expect(elw_seite.get_by_test_id("zugang-elw")).to_have_count(0)
    qr_geladen(elw_seite, ".codes img")
    elw_seite.get_by_role("button", name="Schließen").click()
    expect(elw_seite.get_by_test_id("zugang-melder")).to_have_count(0)


def ohne_adresse(monkeypatch) -> None:
    monkeypatch.delenv("MELDI_ADRESSE", raising=False)
    monkeypatch.setenv("MELDI_ADRESSE_FEHLT", "true")  # wie vom Startfenster, der Server liest es je Anfrage
    get_settings.cache_clear()


def test_ohne_oeffentliche_adresse_zeigt_zugang_nur_einen_hinweis(elw_seite, monkeypatch, waechter):
    """Eigener Proxy ohne `adresse`: Die Links zeigten auf den ELW-Rechner und gingen auf Handys nicht."""
    waechter.erlaube(r"status of 409 .*/api/zugang")
    ohne_adresse(monkeypatch)
    elw_seite.get_by_role("button", name="Zugang").click()
    hinweis = elw_seite.get_by_test_id("zugang-ohne-adresse")
    expect(hinweis).to_contain_text("Keine öffentliche Adresse eingestellt")
    expect(hinweis).to_contain_text("einstellungen.json")
    expect(elw_seite.locator(".codes img")).to_have_count(0)
    expect(elw_seite.get_by_role("button", name="Drucken")).to_have_count(0)
    expect(elw_seite.get_by_text("Kamera des Handys")).to_have_count(0)
    for text in ("#z=", code("melder"), code("elw")):
        assert text not in elw_seite.content()
    elw_seite.get_by_role("button", name="Schließen").click()
    expect(hinweis).to_have_count(0)


def test_ohne_oeffentliche_adresse_laesst_sich_ein_code_trotzdem_ersetzen(elw_seite, monkeypatch, waechter):
    """Widerruf bei verlorenem Handy: Der alte Code ist danach tot, auch wenn es keine QR-Codes gibt."""
    waechter.erlaube(r"status of 409 .*/api/zugang")
    ohne_adresse(monkeypatch)
    alt = code("beobachter")
    elw_seite.get_by_role("button", name="Zugang").click()
    bereich = elw_seite.get_by_test_id("zugang-beobachter")
    bereich.get_by_role("button", name="Code ersetzen").click()
    bereich.get_by_role("button", name="Jetzt ersetzen").click()
    expect(bereich.get_by_role("button", name="Code ersetzen")).to_be_visible()  # Rückfrage geschlossen
    expect(elw_seite.get_by_test_id("zugang-ohne-adresse")).to_be_visible()
    expect(elw_seite.locator(".fehler")).to_have_count(0)
    assert code("beobachter") != alt
    assert elw_seite.request.post("/api/auth/login", data={
        "name": "Alt", "rolle": "beobachter", "zugang": alt}).status == 403
    expect(elw_seite.get_by_role("button", name="Abmelden")).to_be_visible()  # das ELW selbst bleibt angemeldet


def test_melder_sieht_ohne_oeffentliche_adresse_den_hinweis_statt_eines_toten_bildes(melder_seite, monkeypatch, waechter):
    waechter.erwarte_puffer()
    waechter.erlaube(r"status of 409 .*/api/zugang")
    ohne_adresse(monkeypatch)
    melder_seite.locator("header").get_by_role("button", name="Zugang", exact=True).click()
    dialog = melder_seite.get_by_role("dialog", name="Weiteren Melder hinzufügen")
    expect(dialog.get_by_test_id("weiterer-melder-ohne-adresse")).to_contain_text("Keine öffentliche Adresse eingestellt")
    expect(dialog).not_to_contain_text("ließ sich nicht laden")


def drucken_abfangen(page: Page) -> None:
    """Statt des Druckdialogs nur zählen. Der Dialog hielte den Test an."""
    page.evaluate("() => { window.print = () => { window.gedruckt = (window.gedruckt || 0) + 1; }; }")


def nur_das_blatt_beim_drucken(page: Page) -> Locator:
    blatt = page.get_by_test_id("druckblatt")
    expect(blatt).to_be_hidden()  # am Bildschirm unsichtbar
    page.emulate_media(media="print")
    expect(blatt).to_be_visible()
    expect(page.get_by_role("heading", name="Zugang")).to_be_hidden()
    expect(page.get_by_role("button", name="Abmelden")).to_be_hidden()
    page.emulate_media(media="screen")
    return blatt


def test_elw_druckt_einen_code(elw_seite):
    drucken_abfangen(elw_seite)
    elw_seite.get_by_role("button", name="Zugang").click()
    elw_seite.get_by_test_id("zugang-beobachter").get_by_role("button", name="Drucken").click()
    elw_seite.wait_for_function("() => window.gedruckt === 1")
    blatt = nur_das_blatt_beim_drucken(elw_seite)
    expect(blatt.locator("h1")).to_have_text("Beobachter")
    expect(blatt).to_contain_text("Meldi · Test-Einsatz")
    expect(blatt).to_contain_text("Nach dem Einsatz vernichten")
    assert code("beobachter") not in blatt.inner_text()  # der Code steckt nur im QR-Code
    qr_geladen(elw_seite, ".druckblatt img")
    src = blatt.locator("img").get_attribute("src")
    assert src is not None and src.startswith("/api/zugang/beobachter/qr.svg")

    # Ein anderer Code ersetzt das Blatt
    elw_seite.get_by_test_id("zugang-melder").get_by_role("button", name="Drucken").click()
    elw_seite.wait_for_function("() => window.gedruckt === 2")
    expect(blatt.locator("h1")).to_have_text("Melder")
    expect(elw_seite.get_by_test_id("druckblatt")).to_have_count(1)


def test_melder_holt_weiteren_melder_dazu(melder_seite, waechter):
    waechter.erwarte_puffer()  # der Entwurf im Formular bleibt im Puffer
    inhalt = melder_seite.get_by_label("Inhalt", exact=True)
    inhalt.fill("Bleibt stehen")
    knopf = melder_seite.locator("header").get_by_role("button", name="Zugang", exact=True)
    expect(knopf).to_be_visible()
    knopf.click()
    dialog = melder_seite.get_by_role("dialog", name="Weiteren Melder hinzufügen")
    expect(dialog.get_by_role("img")).to_be_visible()
    qr_geladen(melder_seite, ".vollbild img")
    waechter.pruefe_handy(melder_seite)  # Vollbild: Touch-Ziele und Breite
    dialog.get_by_role("button", name="Schließen").click()
    expect(dialog).to_have_count(0)
    expect(inhalt).to_have_value("Bleibt stehen")


def test_beobachter_gibt_keinen_code_weiter(beobachter_seite):
    expect(beobachter_seite.get_by_role("button", name="Zugang", exact=True)).to_have_count(0)
    assert beobachter_seite.request.get("/api/zugang/melder/qr.svg").status == 403


def test_elw_code_oeffnet_auch_die_melder_ansicht(handy):
    page = handy()
    oeffnen(page, "melder", "elw")
    page.get_by_label("Name").fill("Erika ELW")
    page.get_by_label("Funktion").fill("ELW")
    page.get_by_role("button", **ANMELDEN).click()
    expect(page.get_by_role("button", name="Absenden")).to_be_visible()
