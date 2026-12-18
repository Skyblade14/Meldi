"""Zugang per QR-Code im Browser. Ablauf der Sitzung mit Neuanmeldung ohne neuen Scan: test_melden.py."""

import hashlib

import pytest
from cryptography.hazmat.primitives import serialization
from playwright.sync_api import Locator, Page, expect

from tests.conftest import code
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


def sende_text_ohne_erfolg(page: Page) -> None:
    page.get_by_label("An", exact=True).fill("ELW")
    page.get_by_label("Inhalt", exact=True).fill("Nach dem Ersetzen")
    page.get_by_role("button", name="Absenden").click()


def test_elw_zeigt_alle_drei_codes(elw_seite):
    elw_seite.get_by_role("button", name="Zugang").click()
    for rolle in ("melder", "beobachter", "elw"):
        expect(elw_seite.get_by_test_id(f"zugang-{rolle}").get_by_role("img")).to_be_visible()
    qr_geladen(elw_seite, ".codes img")
    expect(elw_seite.get_by_test_id("zugang-zertifikat")).to_have_count(0)  # mit deSEC braucht es keins
    elw_seite.get_by_role("button", name="Schließen").click()
    expect(elw_seite.get_by_test_id("zugang-melder")).to_have_count(0)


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


def test_elw_zeigt_und_druckt_den_zertifikat_code(ca_root, elw_seite):
    """Nur mit der lokalen CA. Die Handys installieren es einmal, danach scannen sie den Melder-Code."""
    pfad, zertifikat = ca_root
    digest = hashlib.sha256(zertifikat.public_bytes(serialization.Encoding.DER)).hexdigest().upper()
    fingerabdruck = ":".join(digest[i : i + 2] for i in range(0, 64, 2))
    drucken_abfangen(elw_seite)
    elw_seite.get_by_role("button", name="Zugang").click()
    kachel = elw_seite.get_by_test_id("zugang-zertifikat")
    expect(kachel.get_by_role("img")).to_be_visible()
    expect(kachel).to_contain_text(fingerabdruck)
    qr_geladen(elw_seite, ".codes img")
    expect(elw_seite.locator(".codes > section").first).to_have_attribute("data-testid", "zugang-zertifikat")

    kachel.get_by_role("button", name="Drucken").click()
    elw_seite.wait_for_function("() => window.gedruckt === 1")
    blatt = nur_das_blatt_beim_drucken(elw_seite)
    expect(blatt.locator("h1")).to_have_text("Zertifikat (einmal je Handy)")
    expect(blatt).to_contain_text(fingerabdruck)
    expect(blatt).to_contain_text("http://127.0.0.1/zertifikat")
    qr_geladen(elw_seite, ".druckblatt img")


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
