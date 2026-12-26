import pytest
from playwright.sync_api import expect

from app.db import new_session
from app.models import Nachricht
from app.services import ablage
from tests.test_rechte import FREMDE_ABLEHNUNG
from tests.ui.conftest import PUFFER_JS, anmelden, beende_sitzungen, sende_text, spreche, warte_bis, zugang_fehlt

pytestmark = pytest.mark.ui


def anzahl() -> int:
    with new_session() as db:
        return db.query(Nachricht).count()


def felder(page):
    return page.get_by_label("An", exact=True), page.get_by_label("Inhalt", exact=True), page.get_by_role("button", name="Absenden")


def test_absenden_erst_bei_gueltigen_feldern(melder_seite, waechter):
    waechter.erwarte_puffer()  # der Entwurf im Formular bleibt im Puffer
    an, inhalt, absenden = felder(melder_seite)
    expect(absenden).to_be_disabled()
    an.fill("Einsatzleitung")
    expect(absenden).to_be_disabled()
    inhalt.fill("   ")
    expect(absenden).to_be_disabled()
    inhalt.fill("Lage stabil")
    expect(absenden).to_be_enabled()
    an.fill("  ")
    expect(absenden).to_be_disabled()


def test_enter_sendet_nur_gueltige_formulare(melder_seite):
    an, inhalt, _ = felder(melder_seite)
    an.fill("Einsatzleitung")
    an.press("Enter")
    expect(melder_seite.get_by_role("status")).to_have_count(0)
    inhalt.fill("Lage stabil")
    an.press("Enter")
    expect(melder_seite.get_by_role("status")).to_contain_text("Nr. 1")
    assert anzahl() == 1


def test_doppelklick_ergibt_eine_nachricht(melder_seite):
    an, inhalt, absenden = felder(melder_seite)
    an.fill("Einsatzleitung")
    inhalt.fill("Lage stabil")
    absenden.dblclick()
    expect(melder_seite.get_by_role("status")).to_contain_text("Nr. 1")
    assert anzahl() == 1


def test_bestaetigung_leert_das_formular_und_merkt_den_empfaenger(melder_seite, waechter):
    waechter.erwarte_puffer()  # der Entwurf im Formular bleibt im Puffer
    sende_text(melder_seite, "Einsatzleitung", "Lage stabil")
    status = melder_seite.get_by_role("status")
    expect(status).to_contain_text("Nachricht Nr. 1 übermittelt")
    expect(status).to_contain_text("an Einsatzleitung")
    an, inhalt, absenden = felder(melder_seite)
    expect(an).to_have_value("")
    expect(inhalt).to_have_value("")
    expect(absenden).to_be_disabled()

    melder_seite.get_by_role("button", name="Einsatzleitung", exact=True).click()
    expect(an).to_have_value("Einsatzleitung")
    expect(melder_seite.get_by_role("heading", name="Gesendet")).to_be_visible()
    melder_seite.get_by_role("button", name="OK").click()
    expect(status).to_have_count(0)


def test_eigene_funktion_wird_nicht_als_empfaenger_vorgeschlagen(melder_seite):
    sende_text(melder_seite, "EA Brand", "An mich selbst")
    expect(melder_seite.locator("form .chips .chip")).to_have_count(0)


def test_gesendete_bleiben_nach_reload(melder_seite):
    sende_text(melder_seite, "ELW", "Bleibt sichtbar")
    melder_seite.reload()
    expect(melder_seite.locator(".gesendet")).to_contain_text("Bleibt sichtbar")


def test_netzfehler_beim_absenden_wird_gespeichert_und_von_hand_gesendet(melder_seite, waechter):
    """Ohne Antwort des ELW bleibt die Nachricht im Puffer und geht nie von selbst raus (Näheres: test_offline.py)."""
    waechter.erlaube("ERR_FAILED")
    melder_seite.route("**/api/messages", lambda r: r.abort(), times=1)
    an, inhalt, absenden = felder(melder_seite)
    an.fill("ELW")
    inhalt.fill("Wichtige Meldung")
    absenden.click()
    expect(melder_seite.get_by_test_id("meldung")).to_contain_text("Gespeichert. Sobald das ELW erreichbar ist")
    expect(inhalt).to_have_value("")
    assert anzahl() == 0
    melder_seite.evaluate("window.dispatchEvent(new Event('online'))")
    expect(melder_seite.get_by_test_id("offline-leiste")).to_have_count(0)  # das ELW antwortet wieder
    assert anzahl() == 0
    melder_seite.get_by_test_id("puffer-eintrag").get_by_role("button", name="Öffnen").click()
    expect(inhalt).to_have_value("Wichtige Meldung")
    absenden.click()
    expect(melder_seite.get_by_role("status")).to_contain_text("Nachricht Nr. 1 übermittelt")
    assert anzahl() == 1


def test_nas_fehler_text_bleibt_und_erneutes_senden_klappt(melder_seite, waechter, monkeypatch):
    waechter.erlaube("status of 503")

    def kaputt(*_a, **_kw):
        raise OSError("NAS weg")

    monkeypatch.setattr(ablage, "schreibe_nachricht", kaputt)
    an, inhalt, absenden = felder(melder_seite)
    an.fill("ELW")
    inhalt.fill("Wichtige Meldung")
    absenden.click()
    expect(melder_seite.get_by_text("Einsatzablage nicht beschreibbar")).to_be_visible()
    expect(inhalt).to_have_value("Wichtige Meldung")
    assert anzahl() == 0

    monkeypatch.undo()
    absenden.click()
    expect(melder_seite.get_by_role("status")).to_contain_text("Nr. 1")
    assert anzahl() == 1


def test_abgelehnte_nachricht_bleibt_auf_dem_handy(melder_seite, waechter):
    """Hält der Server die Anfrage für fremd (etwa durch den Proxy), geht nichts verloren."""
    waechter.erlaube(r"status of 403 .*/api/messages")
    waechter.erwarte_puffer()  # die abgelehnte Nachricht bleibt auf dem Handy
    abgelehnt = []

    def lehne_ab(route):
        if route.request.method != "POST":
            return route.continue_()
        abgelehnt.append(True)
        route.fulfill(status=403, json={"detail": FREMDE_ABLEHNUNG})

    melder_seite.route("**/api/messages", lehne_ab)
    an, inhalt, absenden = felder(melder_seite)
    an.fill("ELW")
    inhalt.fill("Wichtige Meldung")
    absenden.click()
    expect(melder_seite.get_by_text(f"Nicht übermittelt: {FREMDE_ABLEHNUNG}. Bitte erneut senden.")).to_be_visible()
    expect(an).to_have_value("ELW")
    expect(inhalt).to_have_value("Wichtige Meldung")
    expect(melder_seite.get_by_role("heading", name="Anmelden als Melder")).to_have_count(0)
    expect(melder_seite.get_by_role("button", name="Abmelden")).to_be_visible()
    assert abgelehnt == [True]
    assert anzahl() == 0

    # Der Entwurf wird verzögert geschrieben: erst neu laden, wenn er im Puffer liegt
    warte_bis(melder_seite, lambda: melder_seite.evaluate(PUFFER_JS) == 1)
    melder_seite.reload()
    eintrag = melder_seite.get_by_test_id("puffer-eintrag")
    expect(eintrag).to_have_count(1)
    expect(eintrag).to_contain_text("an ELW")
    eintrag.get_by_role("button", name="Öffnen").click()
    expect(inhalt).to_have_value("Wichtige Meldung")
    assert anzahl() == 0


def test_verlorene_antwort_ergibt_keine_dublette(melder_seite, waechter):
    waechter.erlaube("ERR_FAILED")

    def antwort_geht_verloren(route):
        route.fetch()  # der Server speichert
        route.abort()

    melder_seite.route("**/api/messages", antwort_geht_verloren, times=1)
    an, inhalt, absenden = felder(melder_seite)
    an.fill("ELW")
    inhalt.fill("Einmal bitte")
    absenden.click()
    expect(melder_seite.get_by_test_id("meldung")).to_contain_text("Gespeichert. Sobald das ELW erreichbar ist")
    assert anzahl() == 1
    melder_seite.evaluate("window.dispatchEvent(new Event('online'))")
    expect(melder_seite.get_by_test_id("offline-leiste")).to_have_count(0)
    melder_seite.get_by_test_id("puffer-eintrag").get_by_role("button", name="Öffnen").click()
    absenden.click()  # zweiter Versuch mit derselben Sende-ID
    expect(melder_seite.get_by_role("status")).to_contain_text("Nachricht Nr. 1 übermittelt")
    expect(melder_seite.get_by_test_id("bestaetigung-hinweis")).to_have_count(0)
    assert anzahl() == 1


def test_geaenderter_text_beim_zweiten_versuch_wird_nicht_still_verworfen(melder_seite, waechter):
    """Der ELW hat den Text vom ersten Versuch: Der Melder erfährt, dass seine Änderung nicht mehr gilt."""
    waechter.erlaube("ERR_FAILED")

    def antwort_geht_verloren(route):
        route.fetch()
        route.abort()

    melder_seite.route("**/api/messages", antwort_geht_verloren, times=1)
    an, inhalt, absenden = felder(melder_seite)
    an.fill("ELW")
    inhalt.fill("Erster Text")
    absenden.click()
    expect(melder_seite.get_by_test_id("meldung")).to_contain_text("Gespeichert")
    melder_seite.evaluate("window.dispatchEvent(new Event('online'))")
    expect(melder_seite.get_by_test_id("offline-leiste")).to_have_count(0)
    melder_seite.get_by_test_id("puffer-eintrag").get_by_role("button", name="Öffnen").click()
    expect(inhalt).to_have_value("Erster Text")
    inhalt.fill("Geänderter Text")
    absenden.click()
    expect(melder_seite.get_by_test_id("bestaetigung-hinweis")).to_have_text(
        "Bereits als Nr. 1 übermittelt. Änderungen bitte als neue Nachricht senden."
    )
    with new_session() as db:
        assert [n.inhalt for n in db.query(Nachricht).all()] == ["Erster Text"]


@pytest.mark.parametrize(
    "feld,eingetippt,gespeichert",
    [("an", "Einsatz\u2028leitung", "Einsatz leitung"), ("inhalt", "Lage stabil\x85", "Lage stabil")],
    ids=["an-zeilentrenner", "inhalt-u0085-am-ende"],
)
def test_unsichtbare_steuerzeichen_melden_keine_schon_uebermittelte_nachricht(melder_seite, feld, eingetippt, gespeichert):
    """Der Server ersetzt solche Zeichen. Das Handy darf die Antwort dann nicht für einen früheren Versuch halten."""
    werte = {"an": "Einsatzleitung", "inhalt": "Lage stabil", feld: eingetippt}
    an, inhalt, absenden = felder(melder_seite)
    an.fill(werte["an"])
    inhalt.fill(werte["inhalt"])
    expect({"an": an, "inhalt": inhalt}[feld]).to_have_value(eingetippt)
    absenden.click()
    expect(melder_seite.get_by_role("status")).to_contain_text("Nachricht Nr. 1 übermittelt")
    expect(melder_seite.get_by_test_id("bestaetigung-hinweis")).to_have_count(0)
    with new_session() as db:
        assert [getattr(n, feld) for n in db.query(Nachricht).all()] == [gespeichert]


SCHAD = '<img src=x onerror="window.__xss=1"><script>window.__xss=1</script>'


def test_html_wird_nur_als_text_angezeigt(melder_seite, elw_seite):
    sende_text(melder_seite, SCHAD[:100], SCHAD)
    zeile = elw_seite.get_by_test_id("nachricht-zeile")
    expect(zeile).to_contain_text("<script>")
    zeile.click()
    expect(elw_seite.locator(".inhalt-voll")).to_have_text(SCHAD)
    expect(melder_seite.locator(".gesendet p")).to_have_text(SCHAD)
    for seite in (melder_seite, elw_seite):
        assert seite.evaluate("window.__xss") is None
        assert seite.locator("img[src='x']").count() == 0


def test_emoji_und_zeilenumbrueche_bleiben_erhalten(melder_seite, elw_seite):
    text = "Feuer 🔥 aus\nZeile zwei\n\nÄußerst ß"
    sende_text(melder_seite, "ELW", text)
    elw_seite.get_by_test_id("nachricht-zeile").click()
    assert elw_seite.locator(".inhalt-voll").evaluate("e => e.textContent") == text
    assert elw_seite.locator(".inhalt-voll").evaluate("e => getComputedStyle(e).whiteSpace") == "pre-wrap"


def test_maximale_laenge(melder_seite, waechter):
    waechter.erlaube("status of 422")
    an, inhalt, absenden = felder(melder_seite)
    an.fill("ELW")
    inhalt.fill("x" * 5001)
    absenden.click()
    expect(melder_seite.get_by_text("Eingabe ungültig")).to_be_visible()
    expect(inhalt).to_have_value("x" * 5001)
    inhalt.fill("x" * 5000)
    absenden.click()
    expect(melder_seite.get_by_role("status")).to_contain_text("Nr. 1")


def test_elw_erfasst_ueber_die_melder_ansicht(elw_seite, api_melder):
    with elw_seite.expect_popup() as popup:
        elw_seite.get_by_role("link", name="Nachricht erfassen").click()
    seite = popup.value
    expect(seite.locator(".von strong")).to_have_text("ELW")
    api_melder.sende("Fremde Nachricht")
    sende_text(seite, "EA Brand", "Per Funk: Lage stabil")
    expect(seite.locator(".gesendet article")).to_have_count(1)
    expect(elw_seite.get_by_test_id("nachricht-zeile")).to_have_count(2)


# --- Abgelaufene Sitzung (F7) ---


LOGIN = "Anmelden als Melder"


def neu_anmelden(page) -> None:
    expect(page.get_by_role("heading", name=LOGIN)).to_be_visible()
    expect(page.get_by_text("Anmeldung abgelaufen")).to_be_visible()
    page.get_by_label("Name").fill("Max Melder")
    page.get_by_label("Funktion").fill("EA Brand")
    page.get_by_role("button", name="Anmelden", exact=True).click()


@pytest.fixture
def erlaube_401(waechter):
    waechter.erlaube(r"status of 401")


def test_sitzung_laeuft_beim_tippen_ab_text_bleibt(melder_seite, erlaube_401):
    an, inhalt, absenden = felder(melder_seite)
    an.fill("Einsatzleitung")
    inhalt.fill("Nicht verlieren")
    beende_sitzungen()
    absenden.click()
    neu_anmelden(melder_seite)
    expect(inhalt).to_have_value("Nicht verlieren")
    expect(an).to_have_value("Einsatzleitung")
    expect(melder_seite.get_by_text("Nicht übermittelt")).to_have_count(0)
    absenden.click()
    expect(melder_seite.get_by_role("status")).to_contain_text("Nr. 1")
    assert anzahl() == 1


def test_formular_beim_neu_anmelden_versteckt(melder_seite, erlaube_401, waechter):
    # Sonst ließe es sich vor der Antwort des Logins absenden: 401 mit dem alten Cookie, und nichts passiert.
    waechter.erwarte_puffer()  # der Entwurf im Formular bleibt im Puffer
    an, inhalt, absenden = felder(melder_seite)
    an.fill("Einsatzleitung")
    inhalt.fill("Nicht verlieren")
    beende_sitzungen()
    absenden.click()
    expect(melder_seite.get_by_role("heading", name=LOGIN)).to_be_visible()
    expect(absenden).to_be_hidden()
    expect(inhalt).to_be_hidden()


def test_sitzung_laeuft_bei_der_spracherkennung_ab(melder_seite, erlaube_401, waechter):
    waechter.erwarte_puffer()  # der Entwurf im Formular bleibt im Puffer
    an, inhalt, _ = felder(melder_seite)
    inhalt.fill("Schon getippt")
    beende_sitzungen()
    spreche(melder_seite, "Empfänger sprechen")
    neu_anmelden(melder_seite)
    expect(inhalt).to_have_value("Schon getippt")


def test_sitzung_beim_laden_der_gesendeten_abgelaufen(melder_seite, erlaube_401):
    melder_seite.route("**/api/messages?nur_eigene=true", lambda r: r.fulfill(status=401, json={"detail": "Nicht angemeldet"}))
    melder_seite.reload()
    expect(zugang_fehlt(melder_seite)).to_be_visible()  # Neuladen ohne Sitzung heißt: neu scannen


def test_nach_neuer_anmeldung_nur_die_eigenen_gesendeten(melder_seite, erlaube_401, waechter):
    """Meldet sich jemand anderes an, darf die Liste der vorherigen Anmeldung nicht stehen bleiben."""
    waechter.erwarte_puffer()  # der Entwurf im Formular bleibt im Puffer
    sende_text(melder_seite, "ELW", "Von der alten Anmeldung")
    beende_sitzungen()
    melder_seite.get_by_label("An", exact=True).fill("ELW")
    melder_seite.get_by_label("Inhalt", exact=True).fill("x")
    melder_seite.get_by_role("button", name="Absenden").click()
    neu_anmelden(melder_seite)
    expect(melder_seite.get_by_role("button", name="Absenden")).to_be_enabled()
    expect(melder_seite.locator(".gesendet")).to_have_count(0)


def test_abmelden_verwirft_das_formular(melder_seite):
    """Anders als beim Ablauf: Wer sich selbst abmeldet, gibt das Handy vielleicht weiter."""
    _, inhalt, _ = felder(melder_seite)
    inhalt.fill("Vertraulich")
    melder_seite.get_by_role("button", name="Abmelden").click()
    # Auch der Entwurf zählt als nicht übermittelt: erst nach der Rückfrage ist er weg, samt Puffer.
    dialog = melder_seite.get_by_role("alertdialog")
    expect(dialog).to_contain_text("1 Nachricht nicht übermittelt. Trotzdem abmelden und löschen?")
    dialog.get_by_role("button", name="Abmelden und löschen").click()
    anmelden(melder_seite, "melder", "Nächste Person", "EA Brand")
    expect(inhalt).to_have_value("")
