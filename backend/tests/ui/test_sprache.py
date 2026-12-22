import contextlib
import threading

import httpx
import pytest
from playwright.sync_api import expect

from app.db import new_session
from app.models import Nachricht
from app.services import ablage
from tests.ui.conftest import anmelden, spreche, warte_bis

pytestmark = pytest.mark.ui

EMPFAENGER = "Empfänger sprechen"
INHALT = "Inhalt sprechen"


def an(page):
    return page.get_by_label("An", exact=True)


def inhalt(page):
    return page.get_by_label("Inhalt", exact=True)


def absenden(page):
    return page.get_by_role("button", name="Absenden")


def letzte() -> Nachricht:
    with new_session() as db:
        n = db.query(Nachricht).one()
        _ = n.anhaenge
        return n


def test_ablauf_aufnahme_erkennung_text(melder_seite, stt, waechter):
    waechter.erwarte_puffer()  # der Entwurf im Formular bleibt im Puffer
    stt.anhalten()
    stt.antworten = ["Feuer aus."]
    spreche(melder_seite, INHALT)
    knopf = melder_seite.locator(".rec-btn.processing")
    expect(knopf).to_contain_text("Erkenne")
    expect(knopf).to_be_disabled()
    stt.freigeben()
    expect(inhalt(melder_seite)).to_have_value("Feuer aus.")
    expect(melder_seite.get_by_text("erkannt in")).to_be_visible()
    expect(melder_seite.get_by_role("button", name=INHALT)).to_be_enabled()


def test_empfaenger_mit_hoher_uebereinstimmung_wird_uebernommen(melder_seite, stt, waechter):
    waechter.erwarte_puffer()  # der Entwurf im Formular bleibt im Puffer
    stt.antworten = ["Einsatzleitung"]
    spreche(melder_seite, EMPFAENGER)
    expect(an(melder_seite)).to_have_value("Einsatzleitung")
    # Weitere Treffer über 50 % bleiben als Alternative wählbar.
    melder_seite.get_by_role("button", name="ELW", exact=True).click()
    expect(an(melder_seite)).to_have_value("ELW")
    expect(melder_seite.get_by_text("Meinten Sie")).to_have_count(0)


def test_empfaenger_mit_niedriger_uebereinstimmung_fragt_nach(melder_seite, stt, waechter):
    waechter.erwarte_puffer()  # der Entwurf im Formular bleibt im Puffer
    stt.antworten = ["Atemschutz Trupp zwei."]
    spreche(melder_seite, EMPFAENGER)
    expect(an(melder_seite)).to_have_value("Atemschutz Trupp zwei")
    expect(melder_seite.get_by_text("Meinten Sie")).to_be_visible()
    melder_seite.get_by_role("button", name="EA Atemschutz", exact=True).click()
    expect(an(melder_seite)).to_have_value("EA Atemschutz")


def test_inhalt_in_etappen(melder_seite, stt):
    stt.antworten = ["Erste Etappe.", "Zweite Etappe."]
    an(melder_seite).fill("ELW")
    spreche(melder_seite, INHALT)
    expect(inhalt(melder_seite)).to_have_value("Erste Etappe.")
    spreche(melder_seite, INHALT)
    expect(inhalt(melder_seite)).to_have_value("Erste Etappe. Zweite Etappe.")
    absenden(melder_seite).click()
    expect(melder_seite.get_by_role("status")).to_contain_text("Nr. 1")
    n = letzte()
    assert [a.feld for a in n.anhaenge] == ["inhalt", "inhalt"]
    assert n.eingabe["inhalt"]["rohtext"] == "Erste Etappe. Zweite Etappe."


def test_inhalt_leeren_verwirft_die_aufnahmen(melder_seite, stt):
    stt.antworten = ["Verworfen."]
    an(melder_seite).fill("ELW")
    spreche(melder_seite, INHALT)
    expect(inhalt(melder_seite)).to_have_value("Verworfen.")
    melder_seite.get_by_role("button", name="Inhalt leeren").click()
    expect(inhalt(melder_seite)).to_have_value("")
    inhalt(melder_seite).fill("Getippt")
    absenden(melder_seite).click()
    expect(melder_seite.get_by_role("status")).to_contain_text("Nr. 1")
    n = letzte()
    assert n.anhaenge == []
    assert n.eingabe["inhalt"]["art"] == "text"


def test_nichts_erkannt(melder_seite, stt):
    stt.antworten = [""]
    spreche(melder_seite, INHALT)
    expect(melder_seite.get_by_text("Nichts erkannt")).to_be_visible()
    expect(inhalt(melder_seite)).to_have_value("")


def test_stt_ausfall_tippen_geht_weiter(melder_seite, stt, waechter):
    waechter.erlaube("status of 503")
    stt.antworten = [RuntimeError("Modell fehlt")]
    spreche(melder_seite, INHALT)
    # Die Aufnahme geht nicht verloren: Sie bleibt als Platzhalter im Text und wird später erkannt.
    expect(melder_seite.get_by_text("Spracherkennung im ELW nicht verfügbar. Aufnahme gespeichert")).to_be_visible()
    expect(inhalt(melder_seite)).to_have_value("[Aufnahme 1]")
    melder_seite.get_by_role("button", name="Inhalt leeren").click()  # wer lieber tippt, verwirft sie
    an(melder_seite).fill("ELW")
    inhalt(melder_seite).fill("Getippt statt gesprochen")
    absenden(melder_seite).click()
    expect(melder_seite.get_by_role("status")).to_contain_text("Nr. 1")


def test_stt_ausfall_beim_empfaenger_meldet_den_fehler(melder_seite, stt, waechter):
    waechter.erlaube("status of 503")
    stt.antworten = [RuntimeError("Modell fehlt")]
    spreche(melder_seite, "Empfänger sprechen")
    expect(melder_seite.get_by_text("Spracherkennung nicht verfügbar – bitte tippen")).to_be_visible()
    expect(an(melder_seite)).to_have_value("")


@pytest.mark.parametrize(
    ("fehler", "meldung"),
    [
        ("NotAllowedError", "Mikrofon-Zugriff verweigert"),
        ("NotFoundError", "Mikrofon konnte nicht gestartet werden"),
    ],
)
def test_mikrofon_nicht_nutzbar(handy, fehler, meldung, waechter):
    waechter.erwarte_puffer()  # der Entwurf im Formular bleibt im Puffer
    page = handy(
        # Init-Skripte laufen auch auf about:blank, dort gibt es keine mediaDevices.
        "if (navigator.mediaDevices) navigator.mediaDevices.getUserMedia = "
        f"() => Promise.reject(new DOMException('nein', '{fehler}'));"
    )
    anmelden(page, "melder", "Max Melder", "EA Brand")
    page.get_by_role("button", name=INHALT).click()
    expect(page.get_by_text(meldung)).to_be_visible()
    inhalt(page).fill("Tippen geht")
    expect(inhalt(page)).to_have_value("Tippen geht")


def test_browser_ohne_aufnahme(handy):
    page = handy("delete window.MediaRecorder;")
    anmelden(page, "melder", "Max Melder", "EA Brand")
    expect(page.get_by_text("unterstützt keine Audioaufnahme").first).to_be_visible()
    expect(page.get_by_role("button", name=INHALT)).to_be_disabled()


def test_auto_stopp_bei_stille(melder_seite, stt, waechter):
    waechter.erwarte_puffer()  # der Entwurf im Formular bleibt im Puffer
    stt.antworten = ["Automatisch gestoppt."]
    melder_seite.get_by_role("button", name=INHALT).click()
    expect(inhalt(melder_seite)).to_have_value("Automatisch gestoppt.", timeout=15_000)


def test_beide_mikrofon_knoepfe_gleichzeitig(melder_seite, stt, waechter):
    waechter.erwarte_puffer()  # der Entwurf im Formular bleibt im Puffer
    stt.antworten = ["Einsatzleitung", "Parallel gesprochen."]
    melder_seite.get_by_role("button", name=EMPFAENGER).click()
    melder_seite.get_by_role("button", name=INHALT).click()
    stopp = melder_seite.get_by_role("button", name="Aufnahme beenden")
    expect(stopp).to_have_count(2)
    stopp.first.click()
    expect(stopp).to_have_count(1)
    stopp.first.click()
    expect(an(melder_seite)).not_to_have_value("")
    expect(inhalt(melder_seite)).not_to_have_value("")


# --- Absenden während der Spracheingabe (F5) ---


def test_absenden_gesperrt_waehrend_der_erkennung(melder_seite, stt, waechter):
    waechter.erwarte_puffer()  # der Entwurf im Formular bleibt im Puffer
    an(melder_seite).fill("ELW")
    inhalt(melder_seite).fill("Erste Etappe.")
    expect(absenden(melder_seite)).to_be_enabled()
    stt.anhalten()
    stt.antworten = ["Zweite Etappe."]
    spreche(melder_seite, INHALT)
    expect(melder_seite.locator(".rec-btn.processing")).to_contain_text("Erkenne")
    expect(absenden(melder_seite)).to_be_disabled()
    expect(melder_seite.get_by_text("Spracheingabe läuft")).to_be_visible()
    stt.freigeben()
    expect(inhalt(melder_seite)).to_have_value("Erste Etappe. Zweite Etappe.")
    expect(absenden(melder_seite)).to_be_enabled()
    expect(melder_seite.get_by_text("Spracheingabe läuft")).to_have_count(0)


def test_absenden_gesperrt_waehrend_der_aufnahme(melder_seite, waechter):
    waechter.erwarte_puffer()  # der Entwurf im Formular bleibt im Puffer
    an(melder_seite).fill("ELW")
    inhalt(melder_seite).fill("Text")
    melder_seite.get_by_role("button", name=INHALT).click()
    expect(melder_seite.get_by_role("button", name="Aufnahme beenden")).to_be_visible()
    expect(absenden(melder_seite)).to_be_disabled()


MIKROFON_MERKEN = """
if (navigator.mediaDevices) {
  const original = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
  window.__mikrofone = [];
  navigator.mediaDevices.getUserMedia = async (c) => { const s = await original(c); window.__mikrofone.push(s); return s; };
}
"""


def test_abmelden_waehrend_der_aufnahme_gibt_das_mikrofon_frei(handy):
    page = handy(MIKROFON_MERKEN)
    anmelden(page, "melder", "Max Melder", "EA Brand")
    page.get_by_role("button", name=INHALT).click()
    expect(page.get_by_role("button", name="Aufnahme beenden")).to_be_visible()
    assert page.evaluate("window.__mikrofone[0].getTracks()[0].readyState") == "live"
    page.get_by_role("button", name="Abmelden").click()
    expect(page.get_by_role("button", name="Anmelden", exact=True)).to_be_visible()
    page.wait_for_function("() => window.__mikrofone[0].getTracks().every((t) => t.readyState === 'ended')")


# --- Volle Warteschlange ---


@contextlib.contextmanager
def volle_warteschlange(page, server, stt):
    """Drei Erkennungen derselben Anmeldung hängen (so viele sind erlaubt), bis der Block verlassen wird."""
    cookies = {c["name"]: c["value"] for c in page.context.cookies()}
    antworten: list[int] = []

    def sende():
        r = httpx.post(
            f"{server.url}/api/speech/transcribe",
            cookies=cookies,
            files={"audio": ("a.webm", b"synthetische-aufnahme", "audio/webm")},
            data={"field": "inhalt"},
            timeout=30,
        )
        antworten.append(r.status_code)

    threads = [threading.Thread(target=sende, daemon=True) for _ in range(3)]
    stt.anhalten()
    try:
        for t in threads:
            t.start()
        warte_bis(page, lambda: len(stt.calls) == 3)
        yield
    finally:
        stt.freigeben()
        for t in threads:
            t.join(timeout=10)
    assert antworten == [200, 200, 200]


def test_volle_warteschlange_der_inhalt_bleibt_und_wird_spaeter_erkannt(melder_seite, server, stt, waechter):
    waechter.erlaube("status of 503")
    an(melder_seite).fill("ELW")
    with volle_warteschlange(melder_seite, server, stt):
        spreche(melder_seite, INHALT)
        expect(melder_seite.get_by_text("Aufnahme gespeichert")).to_be_visible()
        expect(inhalt(melder_seite)).to_have_value("[Aufnahme 1]")
        assert len(stt.calls) == 3  # die Aufnahme des Handys wurde nicht angenommen

    stt.antworten = ["Später erkannt."]
    absenden(melder_seite).click()
    expect(inhalt(melder_seite)).to_have_value("Später erkannt.")
    absenden(melder_seite).click()
    expect(melder_seite.get_by_role("status").filter(has_text="Nr. 1")).to_be_visible()
    n = letzte()
    assert n.inhalt == "Später erkannt."
    assert [a.feld for a in n.anhaenge] == ["inhalt"]


def test_volle_warteschlange_beim_empfaenger_erscheint_die_meldung_des_servers(melder_seite, server, stt, waechter):
    waechter.erwarte_puffer()  # der Entwurf im Formular bleibt im Puffer
    waechter.erlaube("status of 503")
    with volle_warteschlange(melder_seite, server, stt):
        spreche(melder_seite, EMPFAENGER)
        expect(melder_seite.get_by_text("Zu viele Aufnahmen warten auf die Erkennung")).to_be_visible()
        expect(an(melder_seite)).to_have_value("")
        expect(inhalt(melder_seite)).to_have_value("")  # ein Empfänger wird nicht zum Nachholen aufgehoben

    stt.antworten = ["Einsatzleitung"]
    spreche(melder_seite, EMPFAENGER)
    expect(an(melder_seite)).to_have_value("Einsatzleitung")


# --- Voller Speicher im ELW ---


def freier_platz(monkeypatch, gigabyte: float) -> None:
    """Was der ELW als frei misst. Die echte Platte wird nie gefüllt."""
    frei = int(gigabyte * 1024**3)
    monkeypatch.setattr(ablage, "freier_platz", lambda _pfad: (frei, 500 * 1024**3), raising=False)


def test_voller_speicher_die_aufnahme_bleibt_und_wird_spaeter_erkannt(melder_seite, stt, waechter, monkeypatch):
    waechter.erlaube("status of 507")
    freier_platz(monkeypatch, 0.5)
    spreche(melder_seite, EMPFAENGER)
    expect(melder_seite.get_by_text("Speicher im ELW voll", exact=True)).to_be_visible()
    expect(an(melder_seite)).to_have_value("")
    an(melder_seite).fill("ELW")
    spreche(melder_seite, INHALT)
    meldung = "Speicher im ELW voll. Aufnahme gespeichert, wird später erkannt"
    expect(melder_seite.get_by_text(meldung, exact=True)).to_be_visible()
    expect(inhalt(melder_seite)).to_have_value("[Aufnahme 1]")
    assert stt.calls == []  # ohne Platz rechnet der ELW nicht

    freier_platz(monkeypatch, 100)
    stt.antworten = ["Später erkannt."]
    absenden(melder_seite).click()
    expect(inhalt(melder_seite)).to_have_value("Später erkannt.")
    absenden(melder_seite).click()
    expect(melder_seite.get_by_role("status").filter(has_text="Nr. 1")).to_be_visible()
    n = letzte()
    assert n.inhalt == "Später erkannt."
    assert [a.feld for a in n.anhaenge] == ["inhalt"]
