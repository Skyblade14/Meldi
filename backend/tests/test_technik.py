"""Technik im Blick: Bewertung, Prüfung der Einsatzablage, Endpunkt. Kein echtes Warten, nie `sleep`."""

import asyncio
import threading
from datetime import timedelta
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app import main
from app.db import utcnow
from app.schemas.technik import AblageOut, LokalOut, SpracherkennungOut, Stufe
from app.services import ablage
from app.services.technik import (
    FREI_FEHLER,
    GB,
    AblageErgebnis,
    AblagePruefung,
    Technik,
    bewerte,
    pruefe_ablage,
    schlimmste,
)
from app.stt.base import Transcript
from tests.conftest import code

# --- bewerte() -----------------------------------------------------------------------------------------------


def sprache(**kw) -> SpracherkennungOut:
    werte = dict(aktiv=True, bereit=True, ladefehler=False, modell="m", warteschlange=0, antwortzeit_s=3.0, anzahl_gemessen=5)
    return SpracherkennungOut(**{**werte, **kw})


def nas(**kw) -> AblageOut:
    werte = dict(
        pfad="/nas", beschreibbar=True, haengt_seit_s=None, frei_bytes=100 * GB, gesamt_bytes=500 * GB,
        letzter_fehler_at=None, letzter_erfolg_at=None,
    )
    return AblageOut(**{**werte, **kw})


def lokal(**kw) -> LokalOut:
    werte = dict(pfad="/daten", frei_bytes=100 * GB, gesamt_bytes=500 * GB, datenbank_bytes=1024)
    return LokalOut(**{**werte, **kw})


def stufen(**kw) -> list[tuple[str, str]]:
    m = bewerte(kw.get("sprache", sprache()), kw.get("nas", nas()), kw.get("lokal", lokal()))
    return [(x.bereich, x.stufe.value) for x in m]


def test_alles_in_ordnung():
    assert stufen() == []
    assert schlimmste([]) == Stufe.OK


def test_spracherkennung_abgeschaltet_modell_laedt_ladefehler():
    assert stufen(sprache=sprache(aktiv=False, bereit=False, modell=None)) == [("spracherkennung", "fehler")]
    assert stufen(sprache=sprache(bereit=False, ladefehler=True)) == [("spracherkennung", "fehler")]
    assert stufen(sprache=sprache(bereit=False)) == [("spracherkennung", "warnung")]


@pytest.mark.parametrize(("schlange", "erwartet"), [(2, []), (3, [("spracherkennung", "warnung")])])
def test_schwelle_warteschlange(schlange, erwartet):
    assert stufen(sprache=sprache(warteschlange=schlange)) == erwartet


@pytest.mark.parametrize(("zeit", "erwartet"), [(10, []), (10.5, [("spracherkennung", "warnung")]), (11, [("spracherkennung", "warnung")])])
def test_schwelle_antwortzeit(zeit, erwartet):
    assert stufen(sprache=sprache(antwortzeit_s=zeit)) == erwartet


def test_ohne_messung_keine_antwortzeit_warnung():
    assert stufen(sprache=sprache(antwortzeit_s=None, anzahl_gemessen=0)) == []


@pytest.mark.parametrize(
    ("frei", "stufe"),
    [(5 * GB, None), (5 * GB - 1, "warnung"), (1 * GB, "warnung"), (1 * GB - 1, "fehler"), (0, "fehler")],
)
def test_schwellen_freier_platz_ablage_und_lokal(frei, stufe):
    erwartet = [(bereich, stufe) for bereich in ("ablage",)] if stufe else []
    assert stufen(nas=nas(frei_bytes=frei)) == erwartet
    assert stufen(lokal=lokal(frei_bytes=frei)) == ([("lokal", stufe)] if stufe else [])


def test_unbekannter_platz_ist_keine_meldung():
    assert stufen(nas=nas(beschreibbar=None, frei_bytes=None, gesamt_bytes=None)) == []


def test_ablage_nicht_beschreibbar_und_haengend():
    assert stufen(nas=nas(beschreibbar=False)) == [("ablage", "fehler")]
    m = bewerte(sprache(), nas(haengt_seit_s=7.4), lokal())
    assert [(x.bereich, x.stufe) for x in m] == [("ablage", Stufe.FEHLER)] and "7 s" in m[0].text


def test_fehler_nach_erfolg_ist_rot_und_erfolg_nach_fehler_wieder_gruen():
    jetzt = utcnow()
    spaeter = jetzt + timedelta(seconds=5)
    assert stufen(nas=nas(letzter_fehler_at=spaeter, letzter_erfolg_at=jetzt)) == [("ablage", "fehler")]
    assert stufen(nas=nas(letzter_fehler_at=spaeter)) == [("ablage", "fehler")]
    assert stufen(nas=nas(letzter_fehler_at=jetzt, letzter_erfolg_at=spaeter)) == []
    assert stufen(nas=nas(letzter_erfolg_at=jetzt)) == []


def test_meldungen_nach_schwere_und_schlimmste_stufe():
    m = bewerte(sprache(warteschlange=4), nas(frei_bytes=GB // 2), lokal(frei_bytes=2 * GB))
    assert [x.stufe for x in m] == [Stufe.FEHLER, Stufe.WARNUNG, Stufe.WARNUNG]
    assert schlimmste([x.stufe for x in m]) == Stufe.FEHLER
    assert schlimmste([Stufe.OK, Stufe.WARNUNG]) == Stufe.WARNUNG


def test_texte_nennen_nur_fehlerklassen():
    m = bewerte(
        sprache(), nas(beschreibbar=False, letzter_fehler_at=utcnow()), lokal(),
        pruef_fehler="PermissionError", schreib_fehler="OSError",
    )
    assert any("PermissionError" in x.text for x in m) and any("OSError" in x.text for x in m)


# --- Laufzeitzustand -----------------------------------------------------------------------------------------


def test_ringpuffer_zaehlt_nur_die_letzten_zehn():
    t = Technik()
    for i in range(12):  # 0 … 11 s Wartezeit plus 1 s Rechnen
        t.merke_erkennung(Transcript(text="", raw_text="", model="m", audio_seconds=1, processing_seconds=1, queue_seconds=i))
    out = t._sprache(None)
    assert out.anzahl_gemessen == 10
    assert out.antwortzeit_s == pytest.approx(sum(i + 1 for i in range(2, 12)) / 10)
    assert not out.aktiv and out.modell is None and out.warteschlange == 0


def test_ohne_erkennung_keine_antwortzeit():
    out = Technik()._sprache(SimpleNamespace(model_name="m", ready=True, pending=2))
    assert (out.antwortzeit_s, out.anzahl_gemessen, out.warteschlange, out.bereit) == (None, 0, 2, True)


# --- AblagePruefung ------------------------------------------------------------------------------------------


class Pruefer:
    """Ersetzt die Prüfung der NAS. Mit `haengen()` bleibt sie stehen, bis `freigeben()` kommt."""

    def __init__(self, uhr: list[float]) -> None:
        self.uhr = uhr
        self.aufrufe = 0
        self.fehler: Exception | None = None
        self.frei = threading.Event()
        self.frei.set()

    def haengen(self) -> None:
        self.frei.clear()

    def freigeben(self) -> None:
        self.frei.set()

    def __call__(self) -> AblageErgebnis:
        self.aufrufe += 1
        self.frei.wait()
        if self.fehler:
            raise self.fehler
        return AblageErgebnis(True, 10 * GB, 100 * GB, None, self.uhr[0])


def pruefung(uhr: list[float], pruefer: Pruefer, warte_s: float = 10) -> AblagePruefung:
    """Großes `warte_s`: `stand()` kehrt sofort zurück, sobald die Prüfung fertig ist. Klein nur, wo gehangen wird."""
    return AblagePruefung(pruefer, jetzt=lambda: uhr[0], warte_s=warte_s)


def lauf(coro_fn):
    asyncio.run(coro_fn())


def test_ergebnis_kommt_innerhalb_der_gueltigkeit_aus_dem_zwischenspeicher():
    uhr = [100.0]
    pruefer = Pruefer(uhr)
    p = pruefung(uhr, pruefer)

    async def ablauf():
        erst, haengt = await p.stand()
        assert erst is not None and erst.beschreibbar and haengt is None
        uhr[0] = 109.9
        await p.stand()
        assert pruefer.aufrufe == 1
        uhr[0] = 110.0
        await p.stand()
        assert pruefer.aufrufe == 2

    lauf(ablauf)


def test_frisch_prueft_sofort_neu():
    uhr = [0.0]
    pruefer = Pruefer(uhr)
    p = pruefung(uhr, pruefer)

    async def ablauf():
        await p.stand()
        await p.stand()
        assert pruefer.aufrufe == 1
        await p.stand(frisch=True)
        assert pruefer.aufrufe == 2

    lauf(ablauf)


def test_haengende_pruefung_blockiert_nicht_und_startet_keine_zweite():
    uhr = [0.0]
    pruefer = Pruefer(uhr)
    pruefer.haengen()
    p = pruefung(uhr, pruefer, warte_s=0.05)

    async def ablauf():
        try:
            ergebnis, haengt = await p.stand()
            assert ergebnis is None and haengt is None  # noch nicht lange genug
            uhr[0] = 4.9
            assert (await p.stand())[1] is None
            uhr[0] = 5.0
            ergebnis, haengt = await p.stand()
            assert ergebnis is None and haengt == pytest.approx(5.0)
            uhr[0] = 60.0
            assert (await p.stand(frisch=True))[1] == pytest.approx(60.0)
            assert pruefer.aufrufe == 1  # auch mit frisch kein zweiter Thread
        finally:
            pruefer.freigeben()
        await asyncio.wait({p._laeuft}, timeout=10)  # erst warten, bis die hängende Prüfung wirklich fertig ist
        uhr[0] = 61.0
        ergebnis, haengt = await p.stand()
        assert ergebnis is not None and ergebnis.beschreibbar and haengt is None
        assert pruefer.aufrufe == 1  # das Ergebnis der hängenden Prüfung zählt, die Uhr ist ihr Ende

    lauf(ablauf)


def test_haengende_pruefung_behaelt_das_letzte_ergebnis():
    uhr = [0.0]
    pruefer = Pruefer(uhr)
    p = pruefung(uhr, pruefer, warte_s=0.05)

    async def ablauf():
        await p.stand()
        pruefer.haengen()
        uhr[0] = 20.0
        try:
            ergebnis, haengt = await p.stand()
            assert ergebnis is not None and ergebnis.zeitpunkt == 0.0 and haengt is None
            uhr[0] = 26.0
            ergebnis, haengt = await p.stand()
            assert ergebnis is not None and haengt == pytest.approx(6.0)
        finally:
            pruefer.freigeben()
        await asyncio.wait({p._laeuft}, timeout=10)
        await p.stand()

    lauf(ablauf)


def test_verspaetet_fertige_pruefung_verhindert_keine_frische():
    """Eine Prüfung, die länger als `warte_s` brauchte und danach fertig wurde, darf `frisch` nicht schlucken."""
    uhr = [0.0]
    pruefer = Pruefer(uhr)
    p = pruefung(uhr, pruefer, warte_s=0.05)

    async def ablauf():
        await p.stand()
        pruefer.haengen()
        uhr[0] = 20.0
        try:
            await p.stand()  # zweite Prüfung startet und hängt
            assert pruefer.aufrufe == 2
        finally:
            pruefer.freigeben()
        await asyncio.wait({p._laeuft}, timeout=10)
        uhr[0] = 80.0
        ergebnis, haengt = await p.stand(frisch=True)
        assert pruefer.aufrufe == 3  # nicht nur das Ergebnis der verspäteten Prüfung übernommen
        assert ergebnis is not None and ergebnis.zeitpunkt == 80.0 and haengt is None

    lauf(ablauf)


def test_verspaetet_fertige_pruefung_wird_bei_altem_ergebnis_neu_gestartet():
    uhr = [0.0]
    pruefer = Pruefer(uhr)
    p = pruefung(uhr, pruefer, warte_s=0.05)

    async def ablauf():
        await p.stand()
        pruefer.haengen()
        uhr[0] = 20.0
        try:
            await p.stand()
        finally:
            pruefer.freigeben()
        await asyncio.wait({p._laeuft}, timeout=10)
        uhr[0] = 100.0  # Ergebnis der verspäteten Prüfung (Zeit 20) ist älter als `gueltig_s`
        await p.stand()
        assert pruefer.aufrufe == 3

    lauf(ablauf)


def test_parallele_aufrufer_teilen_eine_pruefung():
    uhr = [0.0]
    pruefer = Pruefer(uhr)
    p = pruefung(uhr, pruefer)

    async def ablauf():
        ergebnisse = await asyncio.gather(p.stand(), p.stand(), p.stand())
        assert pruefer.aufrufe == 1
        assert all(e is not None and e[0] is not None for e in ergebnisse)

    lauf(ablauf)


def test_ausnahme_in_der_pruefung_ist_nicht_beschreibbar():
    uhr = [0.0]
    pruefer = Pruefer(uhr)
    pruefer.fehler = OSError("geheimer Dateiname.txt")
    p = pruefung(uhr, pruefer)

    async def ablauf():
        ergebnis, _ = await p.stand()
        assert ergebnis is not None and not ergebnis.beschreibbar and ergebnis.fehler == "OSError"
        assert "geheim" not in repr(ergebnis)

    lauf(ablauf)


# --- Prüfung der echten Ablage -------------------------------------------------------------------------------


def test_pruefe_ablage_beschreibbar(db_url):
    e = pruefe_ablage()
    assert e.beschreibbar and e.fehler is None and e.frei_bytes and e.gesamt_bytes
    assert not list(ablage.wurzel().glob(".schreibtest_*"))  # Schreibprobe ist wieder weg


def test_pruefe_ablage_wurzel_ist_eine_datei(db_url, tmp_path, monkeypatch):
    datei = tmp_path / "keine-ablage"
    datei.write_text("x")
    monkeypatch.setattr(ablage, "wurzel", lambda: datei)
    e = pruefe_ablage()
    assert not e.beschreibbar and e.fehler


def test_pruefe_ablage_wurzel_nicht_anlegbar(db_url, tmp_path, monkeypatch):
    datei = tmp_path / "datei"
    datei.write_text("x")
    monkeypatch.setattr(ablage, "wurzel", lambda: datei / "fehlt")
    e = pruefe_ablage()
    assert not e.beschreibbar and e.fehler and e.frei_bytes is None


# --- Endpunkt ------------------------------------------------------------------------------------------------


def test_ablage_nicht_beschreibbar_ist_rot_und_danach_wieder_gruen(viel_platz, elw, monkeypatch):
    assert elw.get("/api/technik", params={"frisch": 1}).json()["ablage"]["beschreibbar"] is True

    def kaputt():
        raise PermissionError("Zugriff verweigert: \\\\nas\\geheim")

    echt = ablage.pruefe_schreibbar
    monkeypatch.setattr(ablage, "pruefe_schreibbar", kaputt)
    r = elw.get("/api/technik", params={"frisch": 1})
    assert r.status_code == 200  # auch bei Rot
    daten = r.json()
    assert daten["stufe"] == "fehler" and daten["ablage"]["beschreibbar"] is False
    assert any(m["bereich"] == "ablage" and m["stufe"] == "fehler" for m in daten["meldungen"])
    assert "PermissionError" in r.text and "geheim" not in r.text  # nur die Klasse, nie der Text

    monkeypatch.setattr(ablage, "pruefe_schreibbar", echt)  # nicht undo(): `viel_platz` soll bleiben
    daten = elw.get("/api/technik", params={"frisch": 1}).json()
    assert daten["stufe"] == "ok" and daten["ablage"]["beschreibbar"] is True


def test_ohne_frisch_gilt_das_zwischengespeicherte_ergebnis(elw, monkeypatch):
    elw.get("/api/technik")

    def kaputt():
        raise PermissionError

    monkeypatch.setattr(ablage, "pruefe_schreibbar", kaputt)
    assert elw.get("/api/technik").json()["ablage"]["beschreibbar"] is True  # noch keine 10 s
    assert elw.get("/api/technik", params={"frisch": 1}).json()["ablage"]["beschreibbar"] is False


def test_fehler_beim_absenden_ist_rot_bis_zum_naechsten_erfolg(viel_platz, melder, elw, monkeypatch):
    def kaputt(*a, **kw):
        raise PermissionError("Datenträger voll")

    echt = ablage.protokolliere
    monkeypatch.setattr(ablage, "protokolliere", kaputt)
    r = melder.post("/api/messages", json={"an": "ELW", "inhalt": "Lage"})
    assert r.status_code == 503

    daten = elw.get("/api/technik").json()
    assert daten["stufe"] == "fehler" and daten["ablage"]["letzter_fehler_at"] is not None
    assert daten["ablage"]["letzter_erfolg_at"] is None
    assert any("PermissionError" in m["text"] for m in daten["meldungen"])

    monkeypatch.setattr(ablage, "protokolliere", echt)  # nicht undo(): `viel_platz` soll bleiben
    assert melder.post("/api/messages", json={"an": "ELW", "inhalt": "Lage"}).status_code == 201
    daten = elw.get("/api/technik").json()
    assert daten["stufe"] == "ok" and daten["ablage"]["letzter_erfolg_at"] is not None


def test_statuswechsel_zaehlt_als_erfolg(melder, elw):
    nid = melder.post("/api/messages", json={"an": "ELW", "inhalt": "Lage"}).json()["id"]
    assert elw.put(f"/api/messages/{nid}/status", json={"status": "erledigt"}).status_code == 200
    assert elw.get("/api/technik").json()["ablage"]["letzter_erfolg_at"] is not None


def test_erkennungen_fliessen_in_die_antwortzeit(melder, elw, stt):
    assert elw.get("/api/technik").json()["spracherkennung"]["antwortzeit_s"] is None
    for _ in range(2):
        r = melder.post("/api/speech/transcribe", data={"field": "inhalt"}, files={"audio": ("a.webm", b"x", "audio/webm")})
        assert r.status_code == 200
    s = elw.get("/api/technik").json()["spracherkennung"]
    assert s["anzahl_gemessen"] == 2 and s["antwortzeit_s"] == pytest.approx(0.1)


def test_verbindungen_zaehlen_offene_live_kanaele(elw):
    assert elw.get("/api/technik").json()["verbindungen"] == 0
    with elw.websocket_connect("/api/ws/elw"):
        assert elw.get("/api/technik").json()["verbindungen"] == 1


def test_ladefehler_des_modells_ist_rot_und_steht_in_health(app, stt, elw):
    def kaputt():
        raise RuntimeError("Modell fehlt")

    stt.ready = False
    stt.load = kaputt
    assert app.state.technik.stt_ladefehler is False
    main._load_stt(stt, app.state.technik)

    daten = elw.get("/api/technik").json()
    assert daten["stufe"] == "fehler" and daten["spracherkennung"]["ladefehler"] is True
    assert any(m["bereich"] == "spracherkennung" and m["stufe"] == "fehler" for m in daten["meldungen"])
    assert TestClient(app).get("/api/health").json() == {"ok": True, "stt_bereit": False, "stt_fehler": True, "stt_modell": "fake"}


def test_ladefehler_ist_vergessen_sobald_die_erkennung_doch_bereit_ist(viel_platz, app, stt, elw):
    """Die Engine lädt bei der nächsten Erkennung erneut. Läuft sie dann, darf der alte Fehler nicht rot bleiben."""

    def kaputt():
        raise RuntimeError("Modell fehlt")

    stt.ready = False
    stt.load = kaputt
    main._load_stt(stt, app.state.technik)
    assert elw.get("/api/technik").json()["stufe"] == "fehler"

    stt.ready = True  # spätere Erkennung hat das Modell nachgeladen
    daten = elw.get("/api/technik").json()
    assert daten["spracherkennung"]["bereit"] is True and daten["spracherkennung"]["ladefehler"] is False
    assert daten["stufe"] == "ok" and daten["meldungen"] == []
    assert TestClient(app).get("/api/health").json() == {"ok": True, "stt_bereit": True, "stt_fehler": False, "stt_modell": "fake"}


def test_health_ohne_ladefehler(app):
    assert TestClient(app).get("/api/health").json()["stt_fehler"] is False


def test_antwort_enthaelt_keine_codes_namen_und_inhalte(app, melder, elw):
    melder.post("/api/messages", json={"an": "ELW", "inhalt": "Geheimtext-4711 Hauptstraße 7"})
    elw.get("/api/technik")  # Prüfung einmal laufen lassen
    text = elw.get("/api/technik", params={"frisch": 1}).text
    for verboten in ("Geheimtext", "Hauptstraße", "Melder 1", "EA Brand", *(code(r) for r in ("melder", "elw", "beobachter"))):
        assert verboten not in text
    assert "no-store" in elw.get("/api/technik").headers["cache-control"]


def test_ohne_anmeldung_und_fuer_andere_rollen_nicht_erreichbar(app, melder, beobachter):
    assert TestClient(app).get("/api/technik").status_code == 401
    assert melder.get("/api/technik").status_code == 403
    assert beobachter.get("/api/technik").status_code == 403


def test_hinweis_zu_abgelehnten_uploads_erst_unter_einem_gb_lokal():
    assert FREI_FEHLER == ablage.MIN_FREI_BYTES

    def texte(**kw) -> str:
        return " ".join(x.text for x in bewerte(sprache(), kw.get("nas", nas()), kw.get("lokal", lokal())))

    hinweis = (
        "Platz auf dem ELW-Rechner schaffen. Fotos und Aufnahmen werden abgelehnt, Textnachrichten gehen weiter. "
        "Bei Verdacht auf ein störendes Gerät unter „Zugang“ den Melder-Code ersetzen: Das meldet alle Melder ab und "
        "löscht ihre nicht abgesendeten Uploads."
    )
    assert texte(lokal=lokal(frei_bytes=GB - 1)).endswith(hinweis)
    knapp = texte(lokal=lokal(frei_bytes=GB))
    assert knapp.endswith("Platz auf dem ELW-Rechner schaffen.")
    assert "abgelehnt" not in knapp
    assert "abgelehnt" not in texte(nas=nas(frei_bytes=0))
