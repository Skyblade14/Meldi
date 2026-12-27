"""Einsätze im Browser verwalten, mit echtem `meldi server`. Den Browser-Speicher prüft in jedem Test der `waechter`.

Die Helfer aus `ui/conftest.py`, die in die Datenbank sehen (`code`, `anmelden`), gehen hier nicht: Der Server ist ein
eigener Prozess und wechselt die Datenbank.
"""

import json
import re

import pytest
from playwright.sync_api import Locator, Page, expect

from app import passwort as elw_passwort
from app.config import get_settings
from app.main import create_app
from tests.test_server_modus import PASSWORT, Meldi
from tests.ui.conftest import LiveServer

pytestmark = pytest.mark.ui

WECHSEL_MS = 60_000
ANMELDEN = {"name": "Anmelden", "exact": True}
KEIN_LAUFENDER = "Es läuft kein Einsatz."
STARTFENSTER_HINWEIS = "Am ELW-Rechner geht es ohne Passwort: im Startfenster „Im Browser öffnen“ wählen."
ORDNER_HINWEIS = (
    "Der Ordner des letzten Einsatzes ist nicht erreichbar. Meldi setzt ihn fort, sobald er wieder da ist."
)


def rueckfrage_wechsel(bezeichnung: str) -> str:
    return (
        f"»{bezeichnung}« läuft gerade. Danach sind alle Melder und Beobachter abgemeldet und müssen den neuen "
        "QR-Code scannen. Nicht übermittelte Nachrichten auf den Handys verfallen. ELW-Plätze bleiben angemeldet."
    )


@pytest.fixture
def server(request, tmp_path, frontend_aktuell):
    """Ersetzt `server` aus `ui/conftest.py` durch `meldi server`. Mit „startfenster“ der gewohnte Testserver."""
    art = getattr(request, "param", "meldi")
    if art == "startfenster":
        request.getfixturevalue("db_url")
        stt = request.getfixturevalue("stt")
        s = LiveServer(lambda: create_app(stt=stt, migrate=False))
        s.start()
        yield s
        s.stop()
        return
    m = Meldi(tmp_path, hauptordner=art != "ohne-hauptordner")
    try:
        m.start()
        yield m
    finally:
        m.schliesse()


def erlaube_neustart(waechter) -> None:
    """Während eines Wechsels ist der Server kurz weg, offene Seiten melden das in der Konsole."""
    waechter.erlaube(r"net::ERR_(CONNECTION_REFUSED|CONNECTION_RESET|EMPTY_RESPONSE|SOCKET_NOT_CONNECTED)")
    waechter.erlaube(r"WebSocket connection to '[^']*/api/ws/elw' failed")


def laufend(page: Page) -> Locator:
    return page.get_by_test_id("laufender-einsatz")


def rueckfrage(page: Page) -> Locator:
    return page.get_by_test_id("rueckfrage")


def zeile(page: Page, bezeichnung: str) -> Locator:
    return page.get_by_test_id("einsatz-zeile").filter(has_text=bezeichnung)


def kopf_einsatz(page: Page) -> Locator:
    return page.locator("header .einsatz")


def verwaltung_anmelden(page: Page, name: str = "Erika ELW") -> None:
    page.goto("/verwaltung/")
    page.get_by_label("Name").fill(name)
    page.get_by_test_id("elw-passwort").fill(PASSWORT)
    page.get_by_role("button", **ANMELDEN).click()
    expect(page.get_by_role("button", name="Abmelden")).to_be_visible()


def gib_namen_ein(page: Page, bezeichnung: str, knopf: str = "Einsatz starten") -> None:
    page.get_by_label("Einsatzname").fill(bezeichnung)
    page.get_by_role("button", name=knopf, exact=True).click()


def in_der_elw_ansicht(page: Page, bezeichnung: str) -> None:
    expect(page).to_have_url(re.compile(r"/elw/$"), timeout=WECHSEL_MS)
    expect(kopf_einsatz(page)).to_have_text(bezeichnung, timeout=WECHSEL_MS)
    expect(page.get_by_test_id("verbindung")).to_have_text("● live")
    expect(page.get_by_role("button", **ANMELDEN)).to_have_count(0)


def starte_einsatz(page: Page, bezeichnung: str) -> None:
    """Von „kein Einsatz“ aus, also ohne Rückfrage."""
    expect(laufend(page)).to_have_text(KEIN_LAUFENDER)
    gib_namen_ein(page, bezeichnung)
    in_der_elw_ansicht(page, bezeichnung)


def wechsle_zu_neuem(page: Page, bezeichnung: str) -> None:
    page.goto("/verwaltung/")
    gib_namen_ein(page, bezeichnung)
    rueckfrage(page).get_by_role("button", name="Jetzt wechseln").click()
    in_der_elw_ansicht(page, bezeichnung)


def sende(page: Page, inhalt: str) -> None:
    r = page.request.post("/api/messages", data={"an": "ELW", "inhalt": inhalt})
    assert r.status == 201, r.text()


def zugangscode(elw: Page, rolle: str) -> str:
    r = elw.request.get("/api/zugang")
    assert r.status == 200, r.text()
    return next(z["link"] for z in r.json() if z["rolle"] == rolle).split("#z=")[1]


def melder_login(page: Page, code: str) -> int:
    daten = {"name": "Probe", "rolle": "melder", "funktion": "EA Brand", "zugang": code}
    return page.request.post("/api/auth/login", data=daten).status


def melde_an(page: Page, ansicht: str, code: str, name: str, funktion: str | None = None) -> None:
    page.goto(f"/{ansicht}/#z={code}")
    page.get_by_label("Name").fill(name)
    if funktion is not None:
        page.get_by_label("Funktion").fill(funktion)
    page.get_by_role("button", **ANMELDEN).click()
    expect(page.get_by_role("button", name="Abmelden")).to_be_visible()


def test_einsatz_anlegen_oeffnet_die_elw_ansicht_ohne_neue_anmeldung(desktop, server, waechter):
    erlaube_neustart(waechter)
    page = desktop()
    page.goto("/verwaltung/")
    expect(page).to_have_title("Meldi – Einsätze")
    expect(page.get_by_role("heading", name="Einsätze", exact=True)).to_be_visible()
    expect(page.get_by_label("Funktion")).to_have_value("ELW")
    expect(page.get_by_test_id("elw-passwort")).to_have_attribute("type", "password")
    expect(page.get_by_label("Einsatzname")).to_have_count(0)

    verwaltung_anmelden(page)
    expect(laufend(page)).to_have_text(KEIN_LAUFENDER)
    expect(page.get_by_role("link", name="Zur ELW-Ansicht")).to_have_count(0)
    expect(page.get_by_role("button", name="Einsatz beenden")).to_have_count(0)
    expect(page.get_by_test_id("einsatz-zeile")).to_have_count(0)
    expect(page.get_by_test_id("hauptordner-hinweis")).to_have_count(0)

    # Solange die Abfrage scheitert, gilt der neue Server als „noch nicht da“: So bleibt der Zustand sicher sichtbar
    page.route("**/api/verwaltung/status", lambda route: route.abort("connectionrefused"))
    gib_namen_ein(page, "Brand Lagerhalle")
    expect(page.get_by_test_id("wechsel-laeuft")).to_contain_text("Meldi startet neu …")
    expect(page.get_by_role("button")).to_have_count(0)
    page.unroute("**/api/verwaltung/status")
    in_der_elw_ansicht(page, "Brand Lagerhalle")
    ordner = list(server.nas.iterdir())
    assert len(ordner) == 1
    datei = json.loads((ordner[0] / "meldi-einsatz.json").read_text(encoding="utf-8"))
    assert datei["bezeichnung"] == "Brand Lagerhalle"

    page.goto("/verwaltung/")
    expect(laufend(page)).to_have_text("Brand Lagerhalle")
    expect(page.get_by_role("link", name="Zur ELW-Ansicht")).to_have_attribute("href", "/elw/")
    expect(page.get_by_role("button", name="Einsatz beenden")).to_be_visible()
    expect(zeile(page, "Brand Lagerhalle")).to_contain_text("läuft")
    expect(zeile(page, "Brand Lagerhalle").get_by_role("button", name="Fortsetzen", exact=True)).to_have_count(0)


def test_wechsel_mit_rueckfrage_und_zurueck_trennt_die_nachrichten(desktop, waechter):
    erlaube_neustart(waechter)
    page = desktop()
    verwaltung_anmelden(page)
    starte_einsatz(page, "Brand A")
    sende(page, "Nur in A")
    expect(page.get_by_test_id("nachricht-zeile")).to_contain_text("Nur in A")

    page.goto("/verwaltung/")
    gib_namen_ein(page, "Brand B")
    expect(rueckfrage(page)).to_have_attribute("role", "dialog")
    expect(rueckfrage(page)).to_contain_text(rueckfrage_wechsel("Brand A"))
    start_id = page.request.get("/api/verwaltung/status").json()["start_id"]
    rueckfrage(page).get_by_role("button", name="Abbrechen").click()
    expect(rueckfrage(page)).to_have_count(0)
    expect(laufend(page)).to_have_text("Brand A")
    daten = page.request.get("/api/verwaltung/einsaetze").json()
    assert daten["start_id"] == start_id and [e["bezeichnung"] for e in daten["einsaetze"]] == ["Brand A"]

    gib_namen_ein(page, "Brand B")
    rueckfrage(page).get_by_role("button", name="Jetzt wechseln").click()
    in_der_elw_ansicht(page, "Brand B")
    expect(page.get_by_text("Noch keine Nachrichten.")).to_be_visible()
    sende(page, "Nur in B")

    page.goto("/verwaltung/")
    expect(page.get_by_test_id("einsatz-zeile")).to_have_count(2)
    expect(page.get_by_test_id("einsatz-zeile").first).to_contain_text("Brand B")  # zuletzt verwendet
    expect(page.get_by_test_id("einsatz-zeile").first).to_contain_text("läuft")
    zeile(page, "Brand A").get_by_role("button", name="Fortsetzen", exact=True).click()
    expect(rueckfrage(page)).to_contain_text(rueckfrage_wechsel("Brand B"))
    rueckfrage(page).get_by_role("button", name="Jetzt wechseln").click()
    in_der_elw_ansicht(page, "Brand A")
    expect(page.get_by_test_id("nachricht-zeile")).to_have_count(1)
    expect(page.get_by_test_id("nachricht-zeile")).to_contain_text("Nur in A")


def test_zweiter_elw_platz_folgt_dem_wechsel_melder_und_beobachter_nicht(desktop, handy, waechter):
    erlaube_neustart(waechter)
    waechter.erlaube(r"status of 401 .*/api/")
    waechter.erlaube(r"status of 412 .*/api/")
    erster = desktop()
    verwaltung_anmelden(erster)
    starte_einsatz(erster, "Brand A")
    code_a = zugangscode(erster, "melder")
    melder, beobachter = handy(), handy()
    melde_an(melder, "melder", code_a, "Max Melder", "EA Brand")
    melde_an(beobachter, "beobachter", zugangscode(erster, "beobachter"), "Bea Beobachter")

    zweiter = desktop()
    zweiter.goto("/elw/")
    zweiter.get_by_label("Name").fill("Platz Zwei")
    zweiter.get_by_test_id("elw-passwort").fill(PASSWORT)
    zweiter.get_by_role("button", **ANMELDEN).click()
    expect(zweiter.get_by_test_id("verbindung")).to_have_text("● live")
    expect(kopf_einsatz(zweiter)).to_have_text("Brand A")

    wechsle_zu_neuem(erster, "Brand B")
    expect(kopf_einsatz(zweiter)).to_have_text("Brand B", timeout=WECHSEL_MS)
    expect(zweiter.get_by_test_id("verbindung")).to_have_text("● live", timeout=WECHSEL_MS)
    expect(zweiter.get_by_role("button", **ANMELDEN)).to_have_count(0)
    sende(erster, "Erste in B")
    expect(zweiter.get_by_test_id("nachricht-zeile")).to_contain_text("Erste in B")

    assert melder.request.get("/api/auth/me").status == 401
    assert beobachter.request.get("/api/auth/me").status == 401
    assert melder_login(melder, code_a) == 403


def test_offener_erfassen_tab_sendet_nicht_in_den_neuen_einsatz(desktop, waechter):
    erlaube_neustart(waechter)
    waechter.erlaube(r"status of 412 .*/api/messages")
    elw = desktop()
    verwaltung_anmelden(elw)
    starte_einsatz(elw, "Brand A")
    uid_a = elw.request.get("/api/auth/me").json()["einsatz_uid"]
    tab = elw.context.new_page()
    tab.goto("/melder/")
    tab.get_by_label("An", exact=True).fill("EA Brand")
    tab.get_by_label("Inhalt", exact=True).fill("Gehört zu Einsatz A")

    wechsle_zu_neuem(elw, "Brand B")

    with tab.expect_navigation(timeout=WECHSEL_MS):
        with tab.expect_response(
            lambda r: r.url.endswith("/api/messages") and r.request.method == "POST"
        ) as antwort:
            tab.get_by_role("button", name="Absenden").click()
    assert antwort.value.status == 412
    assert antwort.value.request.all_headers()["x-meldi-einsatz"] == uid_a
    expect(tab.get_by_label("Inhalt", exact=True)).to_have_value("")  # neu geladen, für Einsatz B
    assert elw.request.get("/api/messages").json() == []


def test_einsatz_beenden_und_fortsetzen(desktop, handy, waechter):
    erlaube_neustart(waechter)
    waechter.erlaube(r"status of 401 .*/api/")
    elw = desktop()
    verwaltung_anmelden(elw)
    starte_einsatz(elw, "Brand A")
    code_a = zugangscode(elw, "melder")
    melder = handy()
    melde_an(melder, "melder", code_a, "Max Melder", "EA Brand")

    elw.goto("/verwaltung/")
    elw.get_by_role("button", name="Einsatz beenden").click()
    expect(rueckfrage(elw)).to_contain_text(
        "»Brand A« beenden? Alle Melder und Beobachter sind dann abgemeldet, und die QR-Codes gelten nicht, "
        "bis der Einsatz fortgesetzt wird."
    )
    rueckfrage(elw).get_by_role("button", name="Abbrechen").click()
    expect(rueckfrage(elw)).to_have_count(0)
    expect(laufend(elw)).to_have_text("Brand A")
    assert melder.request.get("/api/auth/me").status == 200

    elw.get_by_role("button", name="Einsatz beenden").click()
    rueckfrage(elw).get_by_role("button", name="Einsatz beenden").click()
    expect(laufend(elw)).to_have_text(KEIN_LAUFENDER, timeout=WECHSEL_MS)
    expect(elw.get_by_role("button", name="Abmelden")).to_be_visible()
    expect(elw.get_by_role("link", name="Zur ELW-Ansicht")).to_have_count(0)
    assert melder.request.get("/api/auth/me").status == 401
    assert melder_login(melder, code_a) == 403

    zeile(elw, "Brand A").get_by_role("button", name="Fortsetzen", exact=True).click()
    in_der_elw_ansicht(elw, "Brand A")  # ohne Rückfrage, es lief keiner
    assert melder_login(melder, code_a) == 200


def test_ohne_erreichbaren_hauptordner_lokal_anlegen(desktop, server, waechter):
    erlaube_neustart(waechter)
    page = desktop()
    server.nas.rmdir()
    verwaltung_anmelden(page)
    expect(page.get_by_test_id("hauptordner-hinweis")).to_contain_text("Der Hauptordner ist nicht erreichbar.")
    expect(page.get_by_role("button", name="Einsatz starten")).to_have_count(0)

    gib_namen_ein(page, "Brand lokal", knopf="Lokal anlegen")
    in_der_elw_ansicht(page, "Brand lokal")
    assert not server.nas.exists()
    ordner = list((server.data_dir / "akten").iterdir())
    assert len(ordner) == 1 and ordner[0].name.endswith("_Brand-lokal")


@pytest.mark.parametrize("server", ["ohne-hauptordner"], indirect=True)
def test_ohne_eingestellten_hauptordner_steht_der_hinweis_dabei(desktop, server, waechter):
    erlaube_neustart(waechter)
    page = desktop()
    verwaltung_anmelden(page)
    expect(page.get_by_text("Kein Hauptordner eingestellt, Einsätze liegen nur auf diesem Rechner.")).to_be_visible()
    starte_einsatz(page, "Brand A")
    assert len(list((server.data_dir / "akten").iterdir())) == 1


def test_fehlender_ordner_zeigt_hinweis_und_fragt_vor_dem_neuen_ordner(desktop, server, waechter):
    erlaube_neustart(waechter)
    waechter.erlaube(r"status of 503 .*/api/")
    page = desktop()
    verwaltung_anmelden(page)
    starte_einsatz(page, "Brand A")
    ordner = next(server.nas.iterdir())
    page.goto("/verwaltung/")
    server.stop()
    ordner.rename(server.nas.parent / "weg")
    server.start()

    page.goto("/verwaltung/")
    hinweis = page.get_by_test_id("verwaltung-hinweis")
    expect(hinweis).to_have_text(ORDNER_HINWEIS)
    expect(hinweis).to_have_attribute("role", "alert")
    expect(laufend(page)).to_have_text(KEIN_LAUFENDER)
    expect(zeile(page, "Brand A")).to_contain_text("Ordner nicht erreichbar")
    expect(zeile(page, "Brand A").get_by_role("button", name="Fortsetzen", exact=True)).to_have_count(0)
    zeile(page, "Brand A").get_by_role("button", name="In neuem Ordner fortsetzen").click()
    expect(rueckfrage(page)).to_contain_text(
        "Nachrichten und Protokoll werden neu geschrieben. Aufnahmen und Fotos aus dem alten Ordner fehlen und "
        "werden vermerkt."
    )
    assert page.request.get("/api/verwaltung/status").json()["einsatz_laeuft"] is False
    assert list(server.nas.iterdir()) == []


def test_kachel_link_und_hinweis_fuehren_zur_verwaltung(desktop, waechter):
    erlaube_neustart(waechter)
    page = desktop()
    page.goto("/elw/")
    expect(page.get_by_text("Läuft noch kein Einsatz? Unter „Einsätze“ starten.")).to_be_visible()
    expect(page.get_by_text(STARTFENSTER_HINWEIS)).to_have_count(0)
    page.get_by_role("link", name="Einsätze").click()
    expect(page).to_have_url(re.compile(r"/verwaltung/$"))

    page.goto("/")
    kachel = page.get_by_role("link", name="Einsätze")
    expect(kachel).to_contain_text("Einsatz starten, wechseln oder beenden")
    expect(kachel).to_have_attribute("href", "/verwaltung/")

    verwaltung_anmelden(page)
    starte_einsatz(page, "Brand A")
    page.locator("header").get_by_role("link", name="Einsätze").click()
    expect(laufend(page)).to_have_text("Brand A")

    page.get_by_role("button", name="Abmelden").click()
    expect(page.get_by_test_id("elw-passwort")).to_be_visible()
    assert page.request.get("/api/auth/me").status == 401


@pytest.mark.parametrize("server", ["startfenster"], indirect=True)
def test_mit_dem_startfenster_weder_kachel_noch_link_noch_neuer_hinweis(desktop, server):
    page = desktop()

    def oeffne_und_warte(pfad: str) -> None:
        # Erst nach der Antwort prüfen, sonst fehlte der Link auch dann, wenn er gleich noch käme
        with page.expect_response("**/api/verwaltung/status", timeout=7_000) as antwort:
            page.goto(pfad)
        assert antwort.value.json() == {"aktiv": False, "einsatz_laeuft": False, "angemeldet": False, "start_id": ""}

    oeffne_und_warte("/")
    expect(page.get_by_role("link", name="Beobachter")).to_be_visible()
    expect(page.get_by_role("link", name="Einsätze")).to_have_count(0)

    oeffne_und_warte("/elw/")
    expect(page.get_by_text(STARTFENSTER_HINWEIS)).to_be_visible()
    expect(page.get_by_text("Läuft noch kein Einsatz?")).to_have_count(0)
    expect(page.get_by_role("link", name="Einsätze")).to_have_count(0)

    elw_passwort.setze(get_settings().data_dir, PASSWORT)
    page.get_by_label("Name").fill("Platz Zwei")
    page.get_by_test_id("elw-passwort").fill(PASSWORT)
    page.get_by_role("button", **ANMELDEN).click()
    expect(page.get_by_test_id("verbindung")).to_have_text("● live")
    expect(page.get_by_role("link", name="Einsätze")).to_have_count(0)
