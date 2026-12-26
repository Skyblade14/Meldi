"""Offline-Puffer der Melder-Seite: erfassen ohne Verbindung zum ELW, danach von Hand öffnen, prüfen und absenden.

„Verbindung weg“ heißt hier: Der Browser ist im WLAN, aber der ELW-Rechner antwortet nicht. Alle Anfragen an /api
brechen ab. Die Rückkehr löst der Test mit dem `online`-Ereignis aus, statt 15 s auf den Zeitgeber zu warten.
Nach der Rückkehr geht nie etwas von selbst raus: Die Tests prüfen das mit `pruefe_verbindung` und öffnen und senden
den Eintrag dann wie der Melder.
"""

from weakref import WeakKeyDictionary

import httpx
import pytest
from playwright.sync_api import BrowserContext, Page, Request, Route, expect

from app.config import get_settings
from app.db import new_session
from app.models import Einsatz, Nachricht
from app.services import ablage
from app.services.seed import neuer_einsatz
from tests.conftest import code
from tests.ui.conftest import PUFFER_JS, beende_sitzungen, jpeg, oeffnen, spreche, warte_bis, zugang_fehlt

pytestmark = pytest.mark.ui

GESPEICHERT = "Gespeichert. Sobald das ELW erreichbar ist: unter „Nicht übermittelt“ öffnen, prüfen und absenden."
ABGEBROCHEN = r"ERR_FAILED|ERR_INTERNET_DISCONNECTED|Load failed|Fetch API cannot load"
ANMELDEN = {"name": "Anmelden", "exact": True}

# Beide Speicher des Puffers: Einträge und die gespeicherte Anmeldung. Nur die Anzahl, nie der Inhalt.
ANZAHL_ALLES_JS = """
() => new Promise((ok, fehler) => {
  const anfrage = indexedDB.open("meldi-melder");
  anfrage.onerror = () => fehler(anfrage.error);
  anfrage.onsuccess = () => {
    const db = anfrage.result;
    const namen = [...db.objectStoreNames];
    if (!namen.length) { db.close(); return ok({}); }
    const tx = db.transaction(namen, "readonly");
    const ergebnis = {};
    for (const name of namen) {
      const z = tx.objectStore(name).count();
      z.onsuccess = () => { ergebnis[name] = z.result; };
    }
    tx.oncomplete = () => { db.close(); ok(ergebnis); };
    tx.onerror = () => fehler(tx.error);
  };
})
"""


# Schlüssel des Stores „sitzung“ und die Felder der Abmeldemarke, nie Werte außer der Marke selbst
SITZUNG_JS = """
() => new Promise((ok, fehler) => {
  const anfrage = indexedDB.open("meldi-melder");
  anfrage.onerror = () => fehler(anfrage.error);
  anfrage.onsuccess = () => {
    const db = anfrage.result;
    const store = db.transaction("sitzung", "readonly").objectStore("sitzung");
    const schluessel = store.getAllKeys();
    schluessel.onsuccess = () => {
      const marke = store.get("abgemeldet");
      marke.onsuccess = () => { db.close(); ok({ schluessel: schluessel.result, marke: marke.result ? Object.keys(marke.result) : null }); };
    };
  };
})
"""


@pytest.fixture(autouse=True)
def abgebrochene_anfragen(waechter):
    waechter.erlaube(ABGEBROCHEN)


class Funkloch:
    """Der ELW antwortet nicht. Der Browser selbst merkt nichts davon, bis eine Anfrage scheitert."""

    muster = "**/api/**"

    def __init__(self, page: Page) -> None:
        self.page = page
        self.context: BrowserContext = page.context

    def _abbrechen(self, route: Route) -> None:
        route.abort()

    def beginne(self) -> None:
        self.context.route(self.muster, self._abbrechen)
        self.page.evaluate("window.dispatchEvent(new Event('offline'))")  # Anlass für die Prüfung beim ELW
        expect(self.page.get_by_test_id("offline-leiste")).to_have_text("Keine Verbindung zum ELW, Nachrichten werden auf dem Handy gespeichert")

    def ende(self) -> None:
        self.context.unroute(self.muster, self._abbrechen)
        melde_rueckkehr(self.page)
        expect(self.page.get_by_test_id("offline-leiste")).to_have_count(0)


class Absendungen:
    """Zählt POST /api/messages einer Seite, auch solche, die noch unterwegs sind. Ein Eintrag in der Datenbank zeigt
    erst, was angekommen ist: Ein Auto-Senden, dessen Anfrage noch läuft, bliebe unbemerkt. Abgebrochene Anfragen
    (Funkloch) zählen nicht, sie sind nirgends angekommen."""

    _je_seite: "WeakKeyDictionary[Page, Absendungen]" = WeakKeyDictionary()

    def __init__(self, page: Page) -> None:
        self.offen: set[Request] = set()
        page.on("request", self._anfrage)
        page.on("requestfailed", lambda r: self.offen.discard(r))

    def _anfrage(self, request: Request) -> None:
        if request.method == "POST" and request.url.split("?")[0].rstrip("/").endswith("/api/messages"):
            self.offen.add(request)

    @classmethod
    def von(cls, page: Page) -> "Absendungen":
        if page not in cls._je_seite:
            cls._je_seite[page] = cls(page)
        return cls._je_seite[page]


@pytest.fixture(autouse=True)
def zaehle_absendungen(request):
    """Hängt den Zähler früh an, damit ihm keine Anfrage entgeht."""
    if "melder_seite" in request.fixturenames:
        Absendungen.von(request.getfixturevalue("melder_seite"))


def melde_rueckkehr(page: Page) -> None:
    page.evaluate("window.dispatchEvent(new Event('online'))")


def pruefe_verbindung(page: Page) -> None:
    """Lässt die Seite zweimal beim ELW nachfragen. Danach kennt sie die Rückkehr, und alles, was sie von selbst
    gesendet hätte, wäre unterwegs oder angekommen."""
    for _ in range(2):
        with page.expect_response(lambda r: r.url.endswith("/api/health")):
            melde_rueckkehr(page)


def felder(page: Page):
    return page.get_by_label("An", exact=True), page.get_by_label("Inhalt", exact=True), page.get_by_role("button", name="Absenden")


def eintraege(page: Page):
    return page.get_by_test_id("puffer-eintrag")


def puffer_anzahl(page: Page) -> int:
    return page.evaluate(PUFFER_JS)


def warte_auf_leeren_puffer(page: Page) -> None:
    warte_bis(page, lambda: puffer_anzahl(page) == 0)


def sende_offline(page: Page, an: str, inhalt: str, erwartet: int) -> None:
    a, i, absenden = felder(page)
    a.fill(an)
    i.fill(inhalt)
    absenden.click()
    expect(page.get_by_test_id("meldung")).to_have_text(GESPEICHERT + "OK")
    expect(a).to_have_value("")  # das Formular ist sofort frei
    expect(i).to_have_value("")
    expect(eintraege(page)).to_have_count(erwartet)


def oeffne_ersten(page: Page, inhalt: str) -> None:
    """Öffnet den ältesten Eintrag der Liste. Mit Verbindung erkennt die Seite dabei Aufnahmen und lädt Fotos hoch."""
    eintraege(page).first.get_by_role("button", name="Öffnen").click()
    expect(page.get_by_label("Inhalt", exact=True)).to_have_value(inhalt)


def absenden_und_erwarte(page: Page, nr: int) -> None:
    felder(page)[2].click()
    expect(page.get_by_role("status")).to_contain_text(f"Nachricht Nr. {nr} übermittelt")


def nichts_gesendet(page: Page) -> None:
    """Weder angekommen noch unterwegs: Nachrichten gehen nur nach dem Tipp auf „Absenden“ raus."""
    assert nachrichten() == []
    assert Absendungen.von(page).offen == set(), "Die Seite hat von selbst eine Nachricht gesendet"


def nachrichten() -> list[Nachricht]:
    with new_session() as db:
        liste = db.query(Nachricht).order_by(Nachricht.lfd_nr).all()
        for n in liste:
            _ = n.anhaenge
        return liste


# --- Absenden ohne Verbindung ---


def test_zwei_nachrichten_ohne_verbindung_warten_nach_der_rueckkehr_auf_den_melder(melder_seite, elw_seite):
    funkloch = Funkloch(melder_seite)
    funkloch.beginne()
    sende_offline(melder_seite, "Einsatzleitung", "Erste im Funkloch", 1)
    sende_offline(melder_seite, "ELW", "Zweite im Funkloch", 2)
    expect(eintraege(melder_seite).first).to_contain_text("Nicht gesendet · aufgenommen")
    expect(melder_seite.get_by_text("Zum Senden öffnen, prüfen und absenden.")).to_be_visible()
    expect(melder_seite.get_by_role("button", name="Jetzt senden")).to_have_count(0)
    expect(elw_seite.get_by_test_id("nachricht-zeile")).to_have_count(0)

    funkloch.ende()
    pruefe_verbindung(melder_seite)
    expect(elw_seite.get_by_test_id("nachricht-zeile")).to_have_count(0)  # auch nach der Rückkehr geht nichts raus
    nichts_gesendet(melder_seite)
    expect(eintraege(melder_seite)).to_have_count(2)

    # Wie der Melder: öffnen, prüfen, absenden. Die ältere zuerst.
    oeffne_ersten(melder_seite, "Erste im Funkloch")
    absenden_und_erwarte(melder_seite, 1)
    expect(melder_seite.locator(".gesendet article")).to_have_count(1)
    expect(eintraege(melder_seite)).to_have_count(1)
    oeffne_ersten(melder_seite, "Zweite im Funkloch")
    absenden_und_erwarte(melder_seite, 2)
    expect(eintraege(melder_seite)).to_have_count(0)
    zeilen = elw_seite.get_by_test_id("nachricht-zeile")
    expect(zeilen).to_have_count(2)
    expect(zeilen.first).to_contain_text("Zweite im Funkloch")
    expect(melder_seite.locator(".gesendet article").first.get_by_test_id("gesendet-zeit")).to_contain_text("aufgenommen")
    warte_auf_leeren_puffer(melder_seite)

    erste, zweite = nachrichten()
    assert (erste.inhalt, zweite.inhalt) == ("Erste im Funkloch", "Zweite im Funkloch")
    for n in (erste, zweite):
        assert n.erfasst_at is not None and n.abgesendet_at is not None
        assert n.erfasst_at < n.abgesendet_at < n.eingang_at  # aufgenommen, am Handy abgesendet, im ELW eingegangen
        assert n.uhr_abweichung_s is not None
    assert erste.erfasst_at < zweite.erfasst_at


def test_auch_ohne_vorherige_pruefung_wird_der_netzfehler_zum_wartenden_eintrag(melder_seite, elw_seite):
    """Das Handy weiß noch nichts vom Funkloch: Das Senden scheitert ohne Antwort, nichts geht verloren."""
    melder_seite.context.route("**/api/messages", lambda r: r.abort())
    a, i, absenden = felder(melder_seite)
    a.fill("ELW")
    i.fill("Mitten im Absenden weg")
    absenden.click()
    expect(melder_seite.get_by_test_id("meldung")).to_contain_text(GESPEICHERT)
    expect(melder_seite.get_by_test_id("offline-leiste")).to_be_visible()
    expect(melder_seite.locator("p.fehler")).to_have_count(0)
    expect(eintraege(melder_seite)).to_have_count(1)

    melder_seite.context.unroute_all()
    melde_rueckkehr(melder_seite)
    expect(melder_seite.get_by_test_id("offline-leiste")).to_have_count(0)
    pruefe_verbindung(melder_seite)
    expect(elw_seite.get_by_test_id("nachricht-zeile")).to_have_count(0)
    nichts_gesendet(melder_seite)

    oeffne_ersten(melder_seite, "Mitten im Absenden weg")
    absenden_und_erwarte(melder_seite, 1)
    expect(elw_seite.get_by_test_id("nachricht-zeile")).to_contain_text("Mitten im Absenden weg")
    expect(eintraege(melder_seite)).to_have_count(0)
    warte_auf_leeren_puffer(melder_seite)


def test_bricht_die_verbindung_beim_absenden_des_geoeffneten_eintrags_ab_bleibt_er_in_der_liste(melder_seite, elw_seite):
    funkloch = Funkloch(melder_seite)
    funkloch.beginne()
    sende_offline(melder_seite, "ELW", "Zweiter Anlauf", 1)
    funkloch.ende()
    pruefe_verbindung(melder_seite)

    oeffne_ersten(melder_seite, "Zweiter Anlauf")
    melder_seite.context.route("**/api/messages", lambda r: r.abort())  # die Verbindung bricht beim Absenden ab
    felder(melder_seite)[2].click()
    expect(melder_seite.get_by_test_id("meldung")).to_contain_text(GESPEICHERT)
    expect(eintraege(melder_seite)).to_have_count(1)
    expect(eintraege(melder_seite)).to_have_attribute("data-zustand", "entwurf")
    expect(eintraege(melder_seite)).to_contain_text("Nicht gesendet")
    expect(melder_seite.get_by_test_id("offline-leiste")).to_be_visible()

    # Wieder da, aber auch jetzt geht nichts von selbst raus
    melder_seite.context.unroute_all()
    melde_rueckkehr(melder_seite)
    expect(melder_seite.get_by_test_id("offline-leiste")).to_have_count(0)
    pruefe_verbindung(melder_seite)
    expect(elw_seite.get_by_test_id("nachricht-zeile")).to_have_count(0)
    nichts_gesendet(melder_seite)

    oeffne_ersten(melder_seite, "Zweiter Anlauf")
    absenden_und_erwarte(melder_seite, 1)
    warte_auf_leeren_puffer(melder_seite)
    (n,) = nachrichten()
    assert n.erfasst_at < n.abgesendet_at  # die Zeit des ersten Absendens bleibt


def test_empfaenger_ohne_verbindung_nur_per_knopf_oder_tippen(melder_seite):
    # Die Funktionen für die Knöpfe stehen erst im Puffer, wenn die App sie nach der Anmeldung geladen hat
    warte_bis(melder_seite, lambda: melder_seite.evaluate(ANZAHL_ALLES_JS).get("sitzung") == 1)
    funkloch = Funkloch(melder_seite)
    funkloch.beginne()
    sprechen = melder_seite.get_by_role("button", name="Empfänger sprechen")
    expect(sprechen).to_be_disabled()
    expect(melder_seite.get_by_text("Ohne Verbindung nicht möglich")).to_be_visible()
    knoepfe = melder_seite.get_by_test_id("an-funktionen")
    expect(knoepfe.get_by_role("button", name="EA Brand")).to_have_count(0)  # nicht die eigene Funktion
    knoepfe.get_by_role("button", name="EA Atemschutz").click()
    an = melder_seite.get_by_label("An", exact=True)
    expect(an).to_have_value("EA Atemschutz")
    an.fill("Freitext")
    expect(an).to_have_value("Freitext")
    funkloch.ende()
    expect(knoepfe).to_have_count(0)
    expect(sprechen).to_be_enabled()
    an.fill("")  # kein Entwurf zurücklassen
    warte_auf_leeren_puffer(melder_seite)


# --- Aufnahme ---


def test_aufnahme_ohne_verbindung_wird_beim_oeffnen_erkannt_und_erst_nach_dem_absenden_gesendet(melder_seite, elw_seite, stt):
    stt.antworten = ["Feuer im Keller."]
    funkloch = Funkloch(melder_seite)
    funkloch.beginne()
    a, i, absenden = felder(melder_seite)
    a.fill("Einsatzleitung")
    i.fill("Lage:")
    spreche(melder_seite, "Inhalt sprechen")
    expect(i).to_have_value("Lage: [Aufnahme 1]")
    absenden.click()
    expect(melder_seite.get_by_test_id("meldung")).to_contain_text(GESPEICHERT)
    expect(eintraege(melder_seite)).to_contain_text("1 Aufnahme")

    funkloch.ende()
    pruefe_verbindung(melder_seite)
    expect(elw_seite.get_by_test_id("nachricht-zeile")).to_have_count(0)
    assert stt.calls == []  # nichts erkannt
    nichts_gesendet(melder_seite)

    # Öffnen: Die Erkennung läuft, der Text steht im Feld, gesendet ist noch nichts
    eintraege(melder_seite).first.get_by_role("button", name="Öffnen").click()
    expect(i).to_have_value("Lage: Feuer im Keller.")
    expect(absenden).to_be_enabled()
    assert len(stt.calls) == 1
    nichts_gesendet(melder_seite)
    i.fill("Lage: Feuer im Keller. Trupp rückt vor.")  # der Melder prüft und ergänzt
    absenden_und_erwarte(melder_seite, 1)

    zeile = elw_seite.get_by_test_id("nachricht-zeile")
    expect(zeile).to_contain_text("Lage: Feuer im Keller. Trupp rückt vor.")
    zeile.click()
    # Der Melder hat den Text gesehen: nicht als „nicht geprüft“ markiert
    expect(elw_seite.locator(".detail").get_by_test_id("nicht-geprueft-inhalt")).to_have_count(0)
    warte_auf_leeren_puffer(melder_seite)
    (n,) = nachrichten()
    assert n.eingabe["inhalt"].get("geprueft") is not False
    assert n.eingabe["inhalt"]["art"] == "sprache"
    assert [x.art for x in n.anhaenge] == ["audio"]


def test_aufnahme_im_offenen_formular_wird_nach_der_rueckkehr_erkannt_aber_nicht_gesendet(melder_seite, elw_seite, stt):
    stt.antworten = ["Feuer im Keller."]
    funkloch = Funkloch(melder_seite)
    funkloch.beginne()
    a, i, absenden = felder(melder_seite)
    a.fill("Einsatzleitung")
    spreche(melder_seite, "Inhalt sprechen")
    expect(i).to_have_value("[Aufnahme 1]")

    funkloch.ende()
    expect(i).to_have_value("Feuer im Keller.")  # erkannt, sobald das ELW antwortet
    pruefe_verbindung(melder_seite)
    expect(elw_seite.get_by_test_id("nachricht-zeile")).to_have_count(0)
    nichts_gesendet(melder_seite)
    absenden_und_erwarte(melder_seite, 1)
    expect(elw_seite.get_by_test_id("nachricht-zeile")).to_contain_text("Feuer im Keller.")
    warte_auf_leeren_puffer(melder_seite)


def test_absenden_mit_unerkannter_aufnahme_erkennt_nur_und_sendet_erst_beim_zweiten_mal(melder_seite, elw_seite, stt, waechter):
    """Die Erkennung im ELW fällt während der Aufnahme aus: Die Aufnahme bleibt als Platzhalter im Formular."""
    waechter.erlaube(r"status of 503")
    stt.antworten = ["Feuer im Keller."]
    ausfall = lambda r: r.fulfill(status=503, json={"detail": "Spracherkennung nicht verfügbar – bitte tippen"})  # noqa: E731
    melder_seite.context.route("**/api/speech/transcribe", ausfall)
    a, i, absenden = felder(melder_seite)
    a.fill("Einsatzleitung")
    spreche(melder_seite, "Inhalt sprechen")
    expect(i).to_have_value("[Aufnahme 1]")
    melder_seite.context.unroute("**/api/speech/transcribe", ausfall)

    absenden.click()  # erkennt, sendet aber noch nicht
    expect(i).to_have_value("Feuer im Keller.")
    expect(melder_seite.get_by_test_id("absende-hinweis")).to_have_text("Text erkannt, bitte prüfen und erneut absenden")
    expect(absenden).to_be_enabled()
    expect(elw_seite.get_by_test_id("nachricht-zeile")).to_have_count(0)
    nichts_gesendet(melder_seite)

    absenden_und_erwarte(melder_seite, 1)
    expect(melder_seite.get_by_test_id("absende-hinweis")).to_have_count(0)
    expect(elw_seite.get_by_test_id("nachricht-zeile")).to_contain_text("Feuer im Keller.")
    warte_auf_leeren_puffer(melder_seite)


def test_ausfall_der_erkennung_der_melder_tippt_statt_zu_sprechen_und_sendet_ohne_die_aufnahme(melder_seite, elw_seite, waechter):
    """Die Aufnahme bleibt als Platzhalter stehen. Löscht der Melder ihn und tippt den Text, wird nicht erneut erkannt."""
    waechter.erlaube(r"status of 503")
    melder_seite.context.route(
        "**/api/speech/transcribe", lambda r: r.fulfill(status=503, json={"detail": "Spracherkennung nicht verfügbar – bitte tippen"})
    )
    a, i, absenden = felder(melder_seite)
    a.fill("Einsatzleitung")
    spreche(melder_seite, "Inhalt sprechen")
    expect(i).to_have_value("[Aufnahme 1]")
    i.fill("Getippt statt gesprochen")  # der Platzhalter ist gelöscht

    absenden_und_erwarte(melder_seite, 1)
    expect(elw_seite.get_by_test_id("nachricht-zeile")).to_contain_text("Getippt statt gesprochen")
    warte_auf_leeren_puffer(melder_seite)


def test_inhalt_sprechen_kurz_nach_dem_verbindungsverlust_geht_nicht_verloren(melder_seite, stt):
    """Die Erkennung scheitert ohne Antwort: Aus der Aufnahme wird ein Platzhalter statt einer Fehlermeldung."""
    melder_seite.context.route("**/api/speech/transcribe", lambda r: r.abort())
    spreche(melder_seite, "Inhalt sprechen")
    expect(melder_seite.get_by_label("Inhalt", exact=True)).to_have_value("[Aufnahme 1]")
    expect(melder_seite.locator(".rec-msg.fehler")).to_have_count(0)
    melder_seite.get_by_role("button", name="Inhalt leeren").click()  # kein Entwurf zurücklassen
    warte_auf_leeren_puffer(melder_seite)


# --- Entwurf ---


def test_entwurf_mit_foto_ueberlebt_das_neuladen(melder_seite, elw_seite, tmp_path):
    a, i, absenden = felder(melder_seite)
    a.fill("ELW")
    i.fill("Lagebild folgt")
    melder_seite.set_input_files("input[type=file]", jpeg(tmp_path / "lage.jpg"))
    expect(melder_seite.locator(".fotos .status")).to_have_count(0)
    warte_bis(melder_seite, lambda: puffer_anzahl(melder_seite) == 1)

    melder_seite.reload()
    zeile = eintraege(melder_seite)
    expect(zeile).to_have_count(1)
    expect(zeile).to_contain_text("Entwurf")
    expect(zeile).to_contain_text("an ELW")
    expect(zeile).to_contain_text("1 Foto")
    expect(a).to_have_value("")  # das neue Formular ist leer, der Entwurf wartet in der Liste

    zeile.get_by_role("button", name="Öffnen").click()
    expect(a).to_have_value("ELW")
    expect(i).to_have_value("Lagebild folgt")
    expect(melder_seite.get_by_test_id("foto-kachel")).to_have_count(1)
    expect(melder_seite.get_by_test_id("foto-kachel").locator("img")).to_be_visible()
    expect(eintraege(melder_seite)).to_have_count(0)  # der geöffnete Entwurf ist jetzt das Formular
    expect(absenden).to_be_enabled()
    absenden.click()
    expect(melder_seite.get_by_role("status")).to_contain_text("Nr. 1")
    expect(elw_seite.get_by_test_id("nachricht-zeile")).to_contain_text("Lagebild folgt")
    (n,) = nachrichten()
    assert [x.art for x in n.anhaenge] == ["foto"]
    warte_auf_leeren_puffer(melder_seite)


def test_foto_ohne_verbindung_bleibt_im_puffer_und_wird_beim_oeffnen_hochgeladen(melder_seite, elw_seite, tmp_path):
    funkloch = Funkloch(melder_seite)
    funkloch.beginne()
    a, i, absenden = felder(melder_seite)
    a.fill("ELW")
    i.fill("Foto aus dem Funkloch")
    melder_seite.set_input_files("input[type=file]", jpeg(tmp_path / "lage.jpg", gps=True))
    expect(melder_seite.get_by_test_id("foto-kachel").locator("img")).to_be_visible()
    expect(melder_seite.locator(".fotos li.fehler")).to_have_count(0)  # kein roter Fehler
    expect(absenden).to_be_enabled()  # und kein Sperrgrund
    absenden.click()
    expect(eintraege(melder_seite)).to_contain_text("1 Foto")
    funkloch.ende()
    pruefe_verbindung(melder_seite)
    expect(eintraege(melder_seite)).to_have_count(1)
    nichts_gesendet(melder_seite)

    oeffne_ersten(melder_seite, "Foto aus dem Funkloch")
    expect(melder_seite.get_by_test_id("foto-kachel").locator("img")).to_be_visible()
    expect(melder_seite.locator(".fotos .status")).to_have_count(0)  # hochgeladen
    nichts_gesendet(melder_seite)
    absenden_und_erwarte(melder_seite, 1)
    warte_auf_leeren_puffer(melder_seite)
    (n,) = nachrichten()
    (foto,) = n.anhaenge
    assert foto.art == "foto"
    assert foto.meta["gps"] == pytest.approx({"lat": 52.52, "lon": 13.405})


def test_drei_eintraege_mit_foto_kommen_nacheinander_an_wenn_die_grenze_nur_fuer_einen_reicht(
    melder_seite, server, tmp_path, monkeypatch
):
    monkeypatch.setattr(ablage, "MAX_UPLOADS_JE_ANMELDUNG", 1, raising=False)
    funkloch = Funkloch(melder_seite)
    funkloch.beginne()
    for nr in (1, 2, 3):
        melder_seite.set_input_files("input[type=file]", jpeg(tmp_path / f"{nr}.jpg"))
        expect(melder_seite.get_by_test_id("foto-kachel").locator("img")).to_be_visible()
        sende_offline(melder_seite, "ELW", f"Lage {nr}", nr)
    funkloch.ende()
    pruefe_verbindung(melder_seite)

    cookies = {c["name"]: c["value"] for c in melder_seite.context.cookies()}
    for nr in (1, 2, 3):
        oeffne_ersten(melder_seite, f"Lage {nr}")
        warte_bis(melder_seite, lambda: len(list(get_settings().vorlaeufig_dir.rglob("*.json"))) == 1)
        expect(melder_seite.locator(".fotos .status")).to_have_count(0)
        # Die Grenze greift wirklich: Neben dem Foto dieses Eintrags passt nichts mehr.
        r = httpx.post(
            f"{server.url}/api/uploads/foto",
            cookies=cookies,
            files={"datei": ("f.jpg", (tmp_path / "1.jpg").read_bytes(), "image/jpeg")},
        )
        assert (r.status_code, r.json().get("detail")) == (507, "Zu viele Anhänge offen"), r.text
        absenden_und_erwarte(melder_seite, nr)
    expect(eintraege(melder_seite)).to_have_count(0)
    warte_auf_leeren_puffer(melder_seite)
    assert [(n.inhalt, [a.art for a in n.anhaenge]) for n in nachrichten()] == [
        (f"Lage {nr}", ["foto"]) for nr in (1, 2, 3)
    ]


def test_offener_eintrag_ersetzt_das_formular_und_sichert_es_als_entwurf(melder_seite):
    funkloch = Funkloch(melder_seite)
    funkloch.beginne()
    sende_offline(melder_seite, "ELW", "Wartet", 1)
    a, i, _ = felder(melder_seite)
    a.fill("Polizei")
    i.fill("Halber Gedanke")
    eintraege(melder_seite).get_by_role("button", name="Öffnen").click()
    expect(a).to_have_value("ELW")
    expect(i).to_have_value("Wartet")
    zeile = eintraege(melder_seite)
    expect(zeile).to_have_count(1)
    expect(zeile).to_contain_text("Entwurf")
    expect(zeile).to_contain_text("an Polizei")
    zeile.get_by_role("button", name="Löschen").click()
    zeile.get_by_role("button", name="Ja, löschen").click()
    expect(eintraege(melder_seite)).to_have_count(0)
    # Das geöffnete Formular bleibt, bis es gesendet oder geleert ist. Ohne Verbindung wird es wieder gespeichert.
    felder(melder_seite)[2].click()
    expect(melder_seite.get_by_test_id("meldung")).to_contain_text(GESPEICHERT)
    funkloch.ende()
    pruefe_verbindung(melder_seite)
    expect(eintraege(melder_seite)).to_have_count(1)
    nichts_gesendet(melder_seite)
    oeffne_ersten(melder_seite, "Wartet")
    absenden_und_erwarte(melder_seite, 1)
    warte_auf_leeren_puffer(melder_seite)
    assert [n.inhalt for n in nachrichten()] == ["Wartet"]


# --- Anmeldung, Abmelden, Einsatz ---


def lade_login_neu(page: Page, name: str, funktion: str) -> None:
    expect(page.get_by_role("heading", name="Anmelden als Melder")).to_be_visible()
    page.get_by_label("Name").fill(name)
    page.get_by_label("Funktion").fill(funktion)
    page.get_by_role("button", **ANMELDEN).click()


def test_ablauf_der_sitzung_im_funkloch_dann_neuanmeldung_ohne_doppelte(melder_seite, waechter):
    waechter.erlaube(r"status of 401")
    funkloch = Funkloch(melder_seite)
    funkloch.beginne()
    sende_offline(melder_seite, "ELW", "Einmal bitte", 1)

    # Die Nachricht kommt beim Server an, die Antwort geht verloren: Das Handy weiß es nicht.
    def antwort_geht_verloren(route: Route) -> None:
        if route.request.method == "POST" and route.request.url.endswith("/api/messages"):
            route.fetch()  # der Server speichert
            route.abort()
        else:
            route.continue_()

    melder_seite.context.unroute(Funkloch.muster, funkloch._abbrechen)
    melder_seite.context.route(Funkloch.muster, antwort_geht_verloren)
    melde_rueckkehr(melder_seite)
    expect(melder_seite.get_by_test_id("offline-leiste")).to_have_count(0)
    pruefe_verbindung(melder_seite)
    nichts_gesendet(melder_seite)  # von selbst geht nichts raus
    oeffne_ersten(melder_seite, "Einmal bitte")
    felder(melder_seite)[2].click()
    warte_bis(melder_seite, lambda: len(nachrichten()) == 1)
    expect(melder_seite.get_by_test_id("meldung")).to_contain_text(GESPEICHERT)
    expect(eintraege(melder_seite)).to_have_count(1)  # nicht bestätigt, bleibt im Puffer

    # Inzwischen läuft die Sitzung ab. Das Handy erfährt es beim nächsten Absenden: Login, der Text bleibt im Formular.
    melder_seite.context.unroute(Funkloch.muster, antwort_geht_verloren)
    beende_sitzungen()
    melde_rueckkehr(melder_seite)
    expect(melder_seite.get_by_test_id("offline-leiste")).to_have_count(0)
    oeffne_ersten(melder_seite, "Einmal bitte")
    felder(melder_seite)[2].click()
    expect(melder_seite.get_by_text("Anmeldung abgelaufen")).to_be_visible()

    lade_login_neu(melder_seite, "Max Melder", "EA Brand")
    expect(melder_seite.get_by_label("Inhalt", exact=True)).to_have_value("Einmal bitte")
    assert len(nachrichten()) == 1
    absenden_und_erwarte(melder_seite, 1)  # über die neue Anmeldung als Duplikat erkannt, nicht doppelt gespeichert
    expect(melder_seite.get_by_test_id("bestaetigung-hinweis")).to_have_count(0)  # derselbe Text, nichts zu melden
    assert len(nachrichten()) == 1
    warte_auf_leeren_puffer(melder_seite)


def test_sitzung_laeuft_im_funkloch_ab_nach_online_start_zeigt_die_rueckkehr_den_login_und_nichts_geht_verloren(
    melder_seite, elw_seite, stt, waechter
):
    """Die Seite startete mit Verbindung. Im Funkloch spricht der Melder, die Sitzung läuft ab. Die Rückkehr erkennt die
    Aufnahme im offenen Formular, der ELW antwortet mit 401: Login, Formular und Puffer bleiben, nichts geht raus."""
    waechter.erlaube(r"status of 401")
    stt.antworten = ["Feuer im Keller."]
    funkloch = Funkloch(melder_seite)
    funkloch.beginne()
    sende_offline(melder_seite, "ELW", "Schon gespeichert", 1)
    a, i, absenden = felder(melder_seite)
    a.fill("Einsatzleitung")
    spreche(melder_seite, "Inhalt sprechen")
    expect(i).to_have_value("[Aufnahme 1]")
    warte_bis(melder_seite, lambda: puffer_anzahl(melder_seite) == 2)  # das Formular als Entwurf

    beende_sitzungen()
    funkloch.ende()
    expect(melder_seite.get_by_text("Anmeldung abgelaufen")).to_be_visible()
    expect(melder_seite.get_by_role("heading", name="Anmelden als Melder")).to_be_visible()
    expect(i).to_be_hidden()  # nicht mit dem alten Cookie absendbar
    assert stt.calls == []  # der ELW hat die Aufnahme ohne Anmeldung nicht angenommen
    assert puffer_anzahl(melder_seite) == 2
    nichts_gesendet(melder_seite)

    lade_login_neu(melder_seite, "Max Melder", "EA Brand")
    expect(i).to_have_value("[Aufnahme 1]")  # das Formular ist noch da
    expect(a).to_have_value("Einsatzleitung")
    expect(eintraege(melder_seite)).to_have_count(1)
    nichts_gesendet(melder_seite)
    absenden.click()  # erkennt erst, sendet noch nicht
    expect(i).to_have_value("Feuer im Keller.")
    expect(melder_seite.get_by_test_id("absende-hinweis")).to_be_visible()
    nichts_gesendet(melder_seite)
    absenden_und_erwarte(melder_seite, 1)
    oeffne_ersten(melder_seite, "Schon gespeichert")
    absenden_und_erwarte(melder_seite, 2)
    warte_auf_leeren_puffer(melder_seite)
    assert [(n.inhalt, n.von_user.name) for n in nachrichten()] == [("Feuer im Keller.", "Max Melder"), ("Schon gespeichert", "Max Melder")]
    assert [x.art for x in nachrichten()[0].anhaenge] == ["audio"]


def fremde_nachricht_im_puffer(melder_seite: Page) -> Funkloch:
    """Max Melder hat im Funkloch eine Nachricht gesammelt, dann läuft die Sitzung ab."""
    funkloch = Funkloch(melder_seite)
    funkloch.beginne()
    sende_offline(melder_seite, "ELW", "Von Max", 1)
    beende_sitzungen()
    return funkloch


def scanne_neu(page: Page) -> None:
    """Die Sitzung ist abgelaufen, ohne dass das Handy es merkt: Wer die Seite neu öffnet, sieht den Login."""
    page.goto("about:blank")
    oeffnen(page, "melder")


def test_andere_person_loeschen(melder_seite, waechter):
    waechter.erlaube(r"status of 401")
    funkloch = fremde_nachricht_im_puffer(melder_seite)
    funkloch.ende()
    scanne_neu(melder_seite)
    lade_login_neu(melder_seite, "Anna Anders", "EA Wasserversorgung")
    dialog = melder_seite.get_by_role("alertdialog")
    expect(dialog).to_contain_text("1 Nachricht von Max Melder (EA Brand). Als Max Melder neu anmelden, oder löschen?")
    dialog.get_by_role("button", name="Löschen").click()
    expect(dialog).to_have_count(0)
    expect(melder_seite.get_by_role("button", name="Abmelden")).to_be_visible()
    expect(eintraege(melder_seite)).to_have_count(0)
    warte_auf_leeren_puffer(melder_seite)
    nichts_gesendet(melder_seite)  # nie unter fremdem Namen gesendet


def test_andere_person_neu_anmelden(melder_seite, waechter):
    waechter.erlaube(r"status of 401")
    funkloch = fremde_nachricht_im_puffer(melder_seite)
    funkloch.ende()
    scanne_neu(melder_seite)
    lade_login_neu(melder_seite, "Anna Anders", "EA Wasserversorgung")
    melder_seite.get_by_role("alertdialog").get_by_role("button", name="Als Max Melder neu anmelden").click()
    expect(melder_seite.get_by_role("heading", name="Anmelden als Melder")).to_be_visible()
    expect(melder_seite.get_by_label("Name")).to_have_value("Max Melder")
    expect(melder_seite.get_by_label("Funktion")).to_have_value("EA Brand")
    nichts_gesendet(melder_seite)  # bisher nichts gesendet
    melder_seite.get_by_role("button", **ANMELDEN).click()
    expect(eintraege(melder_seite)).to_have_count(1)  # als Max angemeldet, die Nachricht wartet in der Liste
    nichts_gesendet(melder_seite)
    oeffne_ersten(melder_seite, "Von Max")
    absenden_und_erwarte(melder_seite, 1)
    (n,) = nachrichten()
    assert (n.von_user.name, n.inhalt) == ("Max Melder", "Von Max")
    warte_auf_leeren_puffer(melder_seite)


def test_abmelden_mit_offenen_eintraegen_fragt_nach_und_leert_den_puffer(melder_seite):
    funkloch = Funkloch(melder_seite)
    funkloch.beginne()
    sende_offline(melder_seite, "ELW", "Eins", 1)
    sende_offline(melder_seite, "ELW", "Zwei", 2)
    abmelden = melder_seite.get_by_role("button", name="Abmelden")
    dialog = melder_seite.get_by_role("alertdialog")

    abmelden.click()
    expect(dialog).to_contain_text("2 Nachrichten nicht übermittelt. Trotzdem abmelden und löschen?")
    dialog.get_by_role("button", name="Abbrechen").click()
    expect(dialog).to_have_count(0)
    expect(abmelden).to_be_visible()
    expect(eintraege(melder_seite)).to_have_count(2)

    abmelden.click()
    dialog.get_by_role("button", name="Abmelden und löschen").click()
    expect(melder_seite.get_by_role("heading", name="Anmelden als Melder")).to_be_visible()
    # Ohne Verbindung bleibt nur die Marke „abgemeldet“, ohne Name und Funktion
    warte_bis(melder_seite, lambda: melder_seite.evaluate(ANZAHL_ALLES_JS) == {"eintraege": 0, "sitzung": 1})
    assert melder_seite.evaluate(SITZUNG_JS) == {"schluessel": ["abgemeldet"], "marke": ["zeit"]}
    nichts_gesendet(melder_seite)


def test_abmelden_ohne_offene_eintraege_fragt_nicht_und_loescht_die_gespeicherte_anmeldung(melder_seite):
    warte_bis(melder_seite, lambda: melder_seite.evaluate(ANZAHL_ALLES_JS).get("sitzung") == 1)
    melder_seite.get_by_role("button", name="Abmelden").click()
    expect(melder_seite.get_by_role("heading", name="Anmelden als Melder")).to_be_visible()
    expect(melder_seite.get_by_role("alertdialog")).to_have_count(0)
    warte_bis(melder_seite, lambda: melder_seite.evaluate(ANZAHL_ALLES_JS) == {"eintraege": 0, "sitzung": 0})


def test_anderer_einsatz_verwirft_die_eintraege_mit_hinweis(melder_seite, waechter):
    waechter.erlaube(r"status of 401")
    funkloch = Funkloch(melder_seite)
    funkloch.beginne()
    sende_offline(melder_seite, "ELW", "Aus dem alten Einsatz", 1)
    # Der Einsatz ist zu Ende, ein neuer läuft mit neuen Codes. Die alte Sitzung gilt nicht mehr.
    with new_session() as db:
        neuer_einsatz(db, "Zweiter Einsatz")
    beende_sitzungen()
    funkloch.ende()

    melder_seite.goto("about:blank")
    melder_seite.goto(f"/melder/#z={code('melder')}")  # der neue QR-Code
    lade_login_neu(melder_seite, "Max Melder", "EA Brand")
    expect(melder_seite.get_by_test_id("hinweis")).to_contain_text(
        "1 nicht übermittelte Nachricht aus einem beendeten Einsatz verworfen"
    )
    expect(melder_seite.get_by_role("alertdialog")).to_have_count(0)  # eigener Name, aber anderer Einsatz: nur Hinweis
    expect(eintraege(melder_seite)).to_have_count(0)
    warte_auf_leeren_puffer(melder_seite)
    nichts_gesendet(melder_seite)
    with new_session() as db:
        assert db.query(Einsatz).filter(Einsatz.ende.is_(None)).count() == 1


# --- Abmelden ohne Verbindung ---


def server_kennt_sitzung(page: Page) -> bool:
    """Gilt das Cookie des Browsers auf dem Server noch? Am Browser vorbei gefragt, das Funkloch betrifft nur ihn."""
    return page.context.request.get("/api/auth/me").status == 200


def test_abmelden_ohne_verbindung_beendet_die_serversitzung_nach_der_rueckkehr(melder_seite, waechter):
    funkloch = Funkloch(melder_seite)
    funkloch.beginne()
    melder_seite.get_by_role("button", name="Abmelden").click()
    expect(melder_seite.get_by_role("heading", name="Anmelden als Melder")).to_be_visible()
    assert server_kennt_sitzung(melder_seite)  # das ELW hat nichts davon erfahren
    warte_bis(melder_seite, lambda: melder_seite.evaluate(SITZUNG_JS)["schluessel"] == ["abgemeldet"])

    funkloch.context.unroute(Funkloch.muster, funkloch._abbrechen)
    melde_rueckkehr(melder_seite)
    warte_bis(melder_seite, lambda: not server_kennt_sitzung(melder_seite))
    warte_bis(melder_seite, lambda: melder_seite.evaluate(SITZUNG_JS)["schluessel"] == [])


def test_neuladen_nach_abmelden_ohne_verbindung_zeigt_den_login_statt_der_alten_anmeldung(melder_seite, waechter):
    funkloch = Funkloch(melder_seite)
    funkloch.beginne()
    melder_seite.get_by_role("button", name="Abmelden").click()
    expect(melder_seite.get_by_role("heading", name="Anmelden als Melder")).to_be_visible()
    assert server_kennt_sitzung(melder_seite)

    # Das ELW ist wieder da, aber die Seite hat es noch nicht bemerkt: Neuladen vor dem nächsten Versuch
    funkloch.context.unroute(Funkloch.muster, funkloch._abbrechen)
    melder_seite.goto("about:blank")  # sonst bliebe es beim Wechsel des Fragments ohne Neuladen
    oeffnen(melder_seite, "melder")  # wie nach erneutem Scan, der Code steht nur in der Adresse
    expect(melder_seite.get_by_role("heading", name="Anmelden als Melder")).to_be_visible()
    expect(melder_seite.get_by_role("button", name="Abmelden")).to_have_count(0)
    assert not server_kennt_sitzung(melder_seite)
    warte_bis(melder_seite, lambda: melder_seite.evaluate(SITZUNG_JS)["schluessel"] == [])


# --- Anhänge fehlen auf dem ELW ---


def test_fehlt_dem_elw_das_foto_wird_es_vom_handy_neu_hochgeladen(melder_seite, elw_seite, tmp_path, waechter):
    from app.services import ablage

    waechter.erlaube(r"status of 409")
    uploads: list[int] = []
    melder_seite.on("response", lambda r: uploads.append(r.status) if r.url.endswith("/api/uploads/foto") else None)
    a, i, absenden = felder(melder_seite)
    a.fill("ELW")
    i.fill("Lagebild folgt")
    melder_seite.set_input_files("input[type=file]", jpeg(tmp_path / "lage.jpg"))
    expect(melder_seite.get_by_test_id("foto-kachel").locator("img")).to_be_visible()
    expect(melder_seite.locator(".fotos .status")).to_have_count(0)  # hochgeladen
    warte_bis(melder_seite, lambda: uploads == [201])
    ablage.aufraeumen()  # wie nach einem Neustart des Servers: Die vorläufigen Uploads sind weg

    absenden.click()  # lädt das Foto im selben Tipp neu hoch und sendet
    expect(melder_seite.get_by_role("status")).to_contain_text("Nachricht Nr. 1 übermittelt")
    expect(melder_seite.locator(".ok .fehler")).to_have_count(0)  # nichts fehlt
    expect(melder_seite.get_by_role("status")).not_to_contain_text("nicht angekommen")
    warte_bis(melder_seite, lambda: uploads == [201, 201])  # erneut vom Handy hochgeladen
    expect(melder_seite.locator("p.fehler")).to_have_count(0)
    expect(elw_seite.get_by_test_id("nachricht-zeile")).to_contain_text("Lagebild folgt")
    (n,) = nachrichten()
    assert [x.art for x in n.anhaenge] == ["foto"]  # kam mit dem Foto an, nicht ohne
    warte_auf_leeren_puffer(melder_seite)


def test_kennt_der_elw_eine_online_erkannte_aufnahme_nicht_mehr_sagt_das_handy_dass_sie_nicht_angekommen_ist(
    melder_seite, elw_seite, stt, waechter
):
    """Online erkannt: Das Audio liegt nur auf dem ELW. Ist es dort weg, lässt es sich nicht erneut hochladen."""
    from app.services import ablage

    waechter.erlaube(r"status of 409")
    stt.antworten = ["Feuer im Keller."]
    a, i, absenden = felder(melder_seite)
    a.fill("Einsatzleitung")
    spreche(melder_seite, "Inhalt sprechen")
    expect(i).to_have_value("Feuer im Keller.")
    ablage.aufraeumen()  # wie nach einem Neustart des Servers

    absenden.click()
    status = melder_seite.get_by_role("status")
    expect(status).to_contain_text("Nachricht Nr. 1 übermittelt")
    expect(status.locator(".fehler")).to_have_text(
        "1 Aufnahme(n) bzw. Foto(s) sind nicht angekommen. Fotos bitte in einer neuen Nachricht erneut senden."
    )
    expect(elw_seite.get_by_test_id("nachricht-zeile")).to_contain_text("Feuer im Keller.")
    (n,) = nachrichten()
    assert n.inhalt == "Feuer im Keller." and n.anhaenge == []  # angekommen, aber ohne die Aufnahme
    assert len(stt.calls) == 1  # nicht noch einmal erkannt: Das Audio ist nicht auf dem Handy
    warte_auf_leeren_puffer(melder_seite)


# --- Spracherkennung im ELW fällt aus ---


def test_ausfall_der_erkennung_beim_oeffnen_zeigt_einen_hinweis_und_der_melder_versucht_es_erneut(melder_seite, elw_seite, stt, waechter):
    waechter.erlaube(r"status of 503")
    stt.antworten = ["Feuer im Keller."]
    funkloch = Funkloch(melder_seite)
    funkloch.beginne()
    a, i, absenden = felder(melder_seite)
    a.fill("Einsatzleitung")
    spreche(melder_seite, "Inhalt sprechen")
    expect(i).to_have_value("[Aufnahme 1]")
    absenden.click()
    expect(eintraege(melder_seite)).to_have_count(1)

    ausfall = lambda r: r.fulfill(status=503, json={"detail": "Spracherkennung nicht verfügbar – bitte tippen"})  # noqa: E731
    melder_seite.context.route("**/api/speech/transcribe", ausfall)
    funkloch.ende()
    eintraege(melder_seite).first.get_by_role("button", name="Öffnen").click()
    expect(melder_seite.get_by_test_id("entwurf-hinweis")).to_have_text("Aufnahmen konnten nicht erkannt werden, bitte erneut versuchen")
    expect(i).to_have_value("[Aufnahme 1]")
    nichts_gesendet(melder_seite)

    melder_seite.context.unroute("**/api/speech/transcribe", ausfall)
    absenden.click()  # erkennt jetzt, sendet aber noch nicht
    expect(i).to_have_value("Feuer im Keller.")
    expect(melder_seite.get_by_test_id("entwurf-hinweis")).to_have_count(0)
    expect(melder_seite.get_by_test_id("absende-hinweis")).to_be_visible()
    nichts_gesendet(melder_seite)
    absenden_und_erwarte(melder_seite, 1)
    expect(elw_seite.get_by_test_id("nachricht-zeile")).to_contain_text("Feuer im Keller.")
    warte_auf_leeren_puffer(melder_seite)


# --- Start ohne Verbindung (Service Worker) ---

WORKER_BEREIT_JS = "navigator.serviceWorker.ready.then((r) => !!r.active)"
WORKER_KONTROLLIERT_JS = "!!navigator.serviceWorker.controller"
OFFLINE_KOPF = "Offline · EA Brand · Max Melder"
KEINE_VERBINDUNG = "Keine Verbindung zum ELW. Seite neu laden, sobald das ELW-WLAN erreichbar ist."


def lade_unter_aufsicht_des_workers(page: Page) -> None:
    """Der Worker installiert nach dem ersten Laden und übernimmt die Seite erst beim nächsten (kein `skipWaiting`)."""
    page.wait_for_function(WORKER_BEREIT_JS)
    page.reload()
    page.wait_for_function(WORKER_KONTROLLIERT_JS)


def lade_ohne_verbindung_neu(page: Page) -> None:
    """Das ganze Handy hat kein Netz, auch der Worker: Die Seite kommt aus seinem Cache."""
    page.context.set_offline(True)
    page.reload()


def kopfzeile(page: Page):
    return page.locator("header.top .wer")


def test_seite_startet_ohne_verbindung_sammelt_und_wartet_auf_den_melder(melder_seite, elw_seite):
    lade_unter_aufsicht_des_workers(melder_seite)
    expect(kopfzeile(melder_seite)).to_have_text("EA Brand · Max Melder")
    warte_bis(melder_seite, lambda: melder_seite.evaluate(ANZAHL_ALLES_JS).get("sitzung") == 1)

    lade_ohne_verbindung_neu(melder_seite)
    expect(kopfzeile(melder_seite)).to_have_text(OFFLINE_KOPF)
    expect(melder_seite.get_by_test_id("offline-leiste")).to_be_visible()
    expect(melder_seite.get_by_role("button", name="Zugang", exact=True)).to_have_count(0)  # braucht den ELW
    sende_offline(melder_seite, "Einsatzleitung", "Nach dem Neuladen im Funkloch", 1)
    expect(eintraege(melder_seite).first).to_contain_text("Nicht gesendet · aufgenommen")
    expect(elw_seite.get_by_test_id("nachricht-zeile")).to_have_count(0)

    melder_seite.context.set_offline(False)
    melde_rueckkehr(melder_seite)
    expect(kopfzeile(melder_seite)).to_have_text("EA Brand · Max Melder")  # vom Server bestätigt
    expect(melder_seite.get_by_test_id("offline-leiste")).to_have_count(0)
    pruefe_verbindung(melder_seite)
    expect(elw_seite.get_by_test_id("nachricht-zeile")).to_have_count(0)
    nichts_gesendet(melder_seite)

    oeffne_ersten(melder_seite, "Nach dem Neuladen im Funkloch")
    absenden_und_erwarte(melder_seite, 1)
    expect(elw_seite.get_by_test_id("nachricht-zeile")).to_contain_text("Nach dem Neuladen im Funkloch")
    expect(eintraege(melder_seite)).to_have_count(0)
    warte_auf_leeren_puffer(melder_seite)
    assert [n.inhalt for n in nachrichten()] == ["Nach dem Neuladen im Funkloch"]


def test_der_worker_haelt_nur_gebaute_dateien_vor_nie_die_api(melder_seite):
    lade_unter_aufsicht_des_workers(melder_seite)
    namen = melder_seite.evaluate("caches.keys()")
    assert len(namen) == 1 and namen[0].startswith("meldi-melder-")
    pfade = melder_seite.evaluate("(n) => caches.open(n).then((c) => c.keys()).then((k) => k.map((a) => new URL(a.url).pathname))", namen[0])
    assert "/melder/" in pfade
    assert not [p for p in pfade if p.startswith("/api")]
    # Der Wächter prüft dasselbe am Testende gegen die Build-Liste, hier nur: Es ist wirklich etwas zwischengespeichert.
    scopes = melder_seite.evaluate("navigator.serviceWorker.getRegistrations().then((r) => r.map((x) => new URL(x.scope).pathname))")
    assert scopes == ["/melder/"]


def test_ohne_verbindung_und_abgelaufene_sitzung_zeigt_die_rueckkehr_den_login_und_der_puffer_bleibt(melder_seite, waechter):
    waechter.erlaube(r"status of 401")
    lade_unter_aufsicht_des_workers(melder_seite)
    warte_bis(melder_seite, lambda: melder_seite.evaluate(ANZAHL_ALLES_JS).get("sitzung") == 1)
    lade_ohne_verbindung_neu(melder_seite)
    expect(kopfzeile(melder_seite)).to_have_text(OFFLINE_KOPF)
    sende_offline(melder_seite, "ELW", "Überlebt den Ablauf", 1)

    # Inzwischen ist die Anmeldung auf dem Server abgelaufen. Der Zugangscode ging beim Neuladen verloren (nie gespeichert).
    beende_sitzungen()
    melder_seite.context.set_offline(False)
    melde_rueckkehr(melder_seite)
    expect(zugang_fehlt(melder_seite)).to_contain_text("Anmeldung abgelaufen")
    expect(melder_seite.get_by_test_id("offline-leiste")).to_have_count(0)
    assert puffer_anzahl(melder_seite) == 1
    nichts_gesendet(melder_seite)

    oeffnen(melder_seite, "melder")  # QR-Code neu gescannt
    lade_login_neu(melder_seite, "Max Melder", "EA Brand")
    expect(eintraege(melder_seite)).to_have_count(1)
    nichts_gesendet(melder_seite)  # auch nach der Anmeldung wartet die Nachricht auf den Melder
    oeffne_ersten(melder_seite, "Überlebt den Ablauf")
    absenden_und_erwarte(melder_seite, 1)
    warte_auf_leeren_puffer(melder_seite)
    assert [n.inhalt for n in nachrichten()] == ["Überlebt den Ablauf"]


def test_ohne_verbindung_und_ohne_gespeicherte_anmeldung_steht_eine_klare_meldung_da(handy):
    page = handy()
    page.goto("/melder/")  # nie angemeldet, nur die Seite geladen
    lade_unter_aufsicht_des_workers(page)
    lade_ohne_verbindung_neu(page)
    expect(page.get_by_test_id("keine-verbindung")).to_have_text(KEINE_VERBINDUNG + "Neu laden")
    expect(page.get_by_role("alert")).to_be_visible()
    expect(page.get_by_role("heading", name="Anmelden als Melder")).to_have_count(0)


def test_abmelden_ohne_verbindung_fragt_nach_und_leert_den_puffer(melder_seite):
    lade_unter_aufsicht_des_workers(melder_seite)
    warte_bis(melder_seite, lambda: melder_seite.evaluate(ANZAHL_ALLES_JS).get("sitzung") == 1)
    lade_ohne_verbindung_neu(melder_seite)
    sende_offline(melder_seite, "ELW", "Wird gelöscht", 1)

    melder_seite.get_by_role("button", name="Abmelden").click()
    dialog = melder_seite.get_by_role("alertdialog")
    expect(dialog).to_contain_text("1 Nachricht nicht übermittelt. Trotzdem abmelden und löschen?")
    dialog.get_by_role("button", name="Abmelden und löschen").click()
    expect(zugang_fehlt(melder_seite)).to_be_visible()  # ohne Code kein Login, der Zugang geht nur über den QR-Code
    expect(kopfzeile(melder_seite)).to_have_count(0)
    # Nur die Abmeldemarke bleibt: keine Einträge, keine Person
    warte_bis(melder_seite, lambda: melder_seite.evaluate(ANZAHL_ALLES_JS) == {"eintraege": 0, "sitzung": 1})
    assert melder_seite.evaluate(SITZUNG_JS) == {"schluessel": ["abgemeldet"], "marke": ["zeit"]}


def test_abmelden_im_offline_start_gilt_nach_dem_neuladen_und_beendet_die_serversitzung_bei_der_rueckkehr(melder_seite, server):
    lade_unter_aufsicht_des_workers(melder_seite)
    warte_bis(melder_seite, lambda: melder_seite.evaluate(ANZAHL_ALLES_JS).get("sitzung") == 1)
    # Wie `Funkloch`: Anfragen an /api brechen ab, bevor sie den Server erreichen. `set_offline` allein ließe im Browser
    # manchmal eine Anfrage durch, und das ELW würde die Abmeldung doch noch sehen.
    funkloch = Funkloch(melder_seite)
    funkloch.context.route(Funkloch.muster, funkloch._abbrechen)
    lade_ohne_verbindung_neu(melder_seite)
    expect(kopfzeile(melder_seite)).to_have_text(OFFLINE_KOPF)

    melder_seite.get_by_role("button", name="Abmelden").click()
    expect(zugang_fehlt(melder_seite)).to_be_visible()
    warte_bis(melder_seite, lambda: melder_seite.evaluate(SITZUNG_JS)["schluessel"] == ["abgemeldet"])
    assert server_kennt_sitzung(melder_seite)  # das ELW hat nichts davon erfahren

    # Neu laden ohne Verbindung: keine „Offline · …“-Anmeldung, sondern die Meldung.
    # Dabei ist der ELW wirklich aus: Beim Neuladen hebt der Browser `set_offline` für einen Augenblick auf. Die alte Seite
    # bekommt `online`, und ihr Abmeldeversuch geht am Funkloch vorbei.
    server.stop()
    melder_seite.reload()
    expect(melder_seite.get_by_test_id("keine-verbindung")).to_be_visible()
    expect(kopfzeile(melder_seite)).to_have_count(0)
    expect(melder_seite.get_by_role("button", name="Abmelden")).to_have_count(0)
    server.start()
    assert server_kennt_sitzung(melder_seite)

    # Verbindung zurück: erst die Serversitzung beenden und die Marke löschen, dann der Login statt der Meldung
    funkloch.context.unroute(Funkloch.muster, funkloch._abbrechen)
    melder_seite.context.set_offline(False)
    melde_rueckkehr(melder_seite)
    warte_bis(melder_seite, lambda: not server_kennt_sitzung(melder_seite))
    warte_bis(melder_seite, lambda: melder_seite.evaluate(SITZUNG_JS)["schluessel"] == [])
    expect(melder_seite.get_by_test_id("keine-verbindung")).to_have_count(0)
    expect(zugang_fehlt(melder_seite)).to_be_visible()
