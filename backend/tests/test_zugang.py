"""Zugang per QR-Code: Anmeldung nur mit gültigem Code, Ersetzen, Fehlversuche, Startfenster."""

import sqlite3

import pytest
from fastapi import HTTPException, Request
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.api.deps import adresse
from app.config import get_settings
from app.db import new_session, utcnow
from app.main import create_app
from app.models import Anmeldung, Einsatz, Rolle, Zugang
from app.services import zugang_service
from app.services.seed import neuer_einsatz
from app.services.zugang_service import Fehlversuche
from tests.conftest import code, login_daten

NACHRICHT = {"an": "ELW", "inhalt": "Lage stabil"}


def login(c: TestClient, rolle: str, zugang: str | None, name: str = "Neu"):
    daten = {"name": name, "rolle": rolle, "funktion": None if rolle == "beobachter" else "EA Brand"}
    if zugang is not None:
        daten["zugang"] = zugang
    return c.post("/api/auth/login", json=daten)


# --- Anmeldung ---


def test_login_ohne_code_wird_abgewiesen(app):
    with TestClient(app) as c:
        assert login(c, "melder", None).status_code == 422
        assert login(c, "melder", "").status_code == 422
        assert login(c, "melder", "x" * 65).status_code == 422


def test_login_mit_falschem_code(app):
    with TestClient(app) as c:
        r = login(c, "melder", "falsch")
        assert r.status_code == 403  # nicht 401: Das Frontend hielte das für eine abgelaufene Sitzung
        assert "QR-Code" in r.json()["detail"]
        assert c.get("/api/auth/me").status_code == 401


@pytest.mark.parametrize(("code_rolle", "rolle"), [("melder", "elw"), ("melder", "beobachter"), ("beobachter", "melder")])
def test_code_einer_anderen_rolle_reicht_nicht(app, code_rolle, rolle):
    with TestClient(app) as c:
        assert login(c, rolle, code(code_rolle)).status_code == 403


@pytest.mark.parametrize("rolle", ["melder", "beobachter", "elw"])
def test_elw_code_gilt_fuer_alle_rollen(app, rolle):
    with TestClient(app) as c:
        assert login(c, rolle, code("elw")).status_code == 200
        assert c.get("/api/auth/me").json()["rolle"] == rolle


def test_anmeldung_merkt_sich_den_code(app):
    with TestClient(app) as c:
        login(c, "melder", code("elw"))
    with new_session() as db:
        anmeldung = db.query(Anmeldung).one()
        assert db.get(Zugang, anmeldung.zugang_id).rolle == Rolle.ELW


def test_falscher_code_beendet_bestehende_sitzung_nicht(melder):
    assert login(melder, "elw", "falsch").status_code == 403
    assert melder.get("/api/auth/me").json()["rolle"] == "melder"


def test_funktionen_nur_mit_code_oder_sitzung(app, melder):
    with TestClient(app) as c:
        assert c.get("/api/auth/funktionen").status_code == 401
        assert c.get("/api/auth/funktionen", headers={"X-Meldi-Zugang": "falsch"}).status_code == 403
        r = c.get("/api/auth/funktionen", headers={"X-Meldi-Zugang": code("beobachter")})
        assert r.status_code == 200 and "EA Brand" in [f["name"] for f in r.json()]
    assert melder.get("/api/auth/funktionen").status_code == 200


# --- Links und QR-Codes ---


def test_elw_sieht_alle_links_melder_nur_den_eigenen(elw, melder, beobachter):
    links = {z["rolle"]: z["link"] for z in elw.get("/api/zugang").json()}
    assert set(links) == {"melder", "beobachter", "elw"}
    assert links["melder"] == f"http://testserver/melder/#z={code('melder')}"
    assert [z["rolle"] for z in melder.get("/api/zugang").json()] == ["melder"]
    assert beobachter.get("/api/zugang").status_code == 403


def test_links_nutzen_meldi_adresse(elw, monkeypatch):
    monkeypatch.setenv("MELDI_ADRESSE", "https://meldi.example/")
    get_settings.cache_clear()
    assert elw.get("/api/zugang").json()[0]["link"] == f"https://meldi.example/melder/#z={code('melder')}"


def _ohne_adresse(monkeypatch):
    """Wie vom Startfenster beim Betrieb hinter eigenem Proxy ohne `adresse` in einstellungen.json."""
    monkeypatch.delenv("MELDI_ADRESSE", raising=False)
    monkeypatch.setenv("MELDI_ADRESSE_FEHLT", "true")
    get_settings.cache_clear()


def test_ohne_oeffentliche_adresse_gibt_es_weder_links_noch_qr_codes(elw, monkeypatch):
    _ohne_adresse(monkeypatch)
    alle = {code(r) for r in ("melder", "beobachter", "elw")}
    antworten = [
        elw.get("/api/zugang"),
        elw.get("/api/zugang/melder/qr.svg"),
        elw.get("/api/zugang/elw/qr.svg"),
    ]
    for r in antworten:
        assert r.status_code == 409
        assert "Keine öffentliche Adresse eingestellt" in r.json()["detail"] and "einstellungen.json" in r.json()["detail"]
        assert not any(c in r.text for c in alle) and r.headers["content-type"] == "application/json"


@pytest.mark.parametrize("rolle", ["melder", "beobachter"])
def test_ersetzen_geht_auch_ohne_oeffentliche_adresse_und_verraet_nichts(elw, monkeypatch, rolle):
    """Widerruf eines Codes (verlorenes Handy) darf nie an der Adresse hängen."""
    alle = {r: code(r) for r in ("melder", "beobachter", "elw")}
    _ohne_adresse(monkeypatch)
    r = elw.post(f"/api/zugang/{rolle}/ersetzen")
    assert r.status_code == 204 and r.content == b""
    neu = {r: code(r) for r in alle}  # frisch aus der Datenbank
    assert neu[rolle] != alle[rolle]
    assert {k: v for k, v in neu.items() if k != rolle} == {k: v for k, v in alle.items() if k != rolle}
    with TestClient(elw.app) as c:  # der alte Code geht nicht mehr, der neue schon
        assert login(c, rolle, alle[rolle]).status_code == 403
        assert login(c, rolle, neu[rolle]).status_code == 200


def test_ersetzen_ohne_oeffentliche_adresse_nur_fuer_das_elw(melder, monkeypatch):
    _ohne_adresse(monkeypatch)
    alt = code("melder")
    assert melder.post("/api/zugang/melder/ersetzen").status_code == 403
    assert code("melder") == alt


def test_ohne_oeffentliche_adresse_bleiben_die_rechte_wie_sie_sind(melder, beobachter, monkeypatch):
    _ohne_adresse(monkeypatch)
    assert melder.get("/api/zugang").status_code == 409
    assert melder.get("/api/zugang/elw/qr.svg").status_code == 403
    assert beobachter.get("/api/zugang").status_code == 403


def test_gesetzte_adresse_gilt_auch_mit_dem_kennzeichen(elw, monkeypatch):
    _ohne_adresse(monkeypatch)
    monkeypatch.setenv("MELDI_ADRESSE", "https://meldi.example")
    get_settings.cache_clear()
    assert elw.get("/api/zugang").json()[0]["link"] == f"https://meldi.example/melder/#z={code('melder')}"
    assert elw.get("/api/zugang/melder/qr.svg").status_code == 200


def test_ohne_kennzeichen_bleibt_alles_wie_bisher(elw):
    """Entwicklung (`npm run dev`) und Betrieb hinter einem Reverse Proxy: Links aus dem Host der Anfrage bzw. MELDI_ADRESSE."""
    assert elw.get("/api/zugang").status_code == 200
    assert elw.get("/api/zugang/melder/qr.svg").status_code == 200


def test_links_ohne_adresse_brauchen_gueltigen_host(elw):
    assert elw.get("/api/zugang", headers={"host": "x/<script>"}).status_code == 400


def test_links_ohne_host_header_brauchen_meldi_adresse(db_url):
    anfrage = Request({"type": "http", "scheme": "http", "headers": [], "path": "/api/zugang"})
    with pytest.raises(HTTPException) as fehler:
        adresse(anfrage)
    assert fehler.value.status_code == 400


def test_links_fuer_die_kommandozeile_ohne_doppelten_schraegstrich(app):
    with new_session() as db:
        zugaenge = zugang_service.aktive(db, db.query(Einsatz).one().id)
        links = zugang_service.links(zugaenge, "https://meldi.example:8443/")
    assert links[Rolle.MELDER] == f"https://meldi.example:8443/melder/#z={code('melder')}"


def test_qr_ist_svg(melder):
    r = melder.get("/api/zugang/melder/qr.svg")
    assert r.status_code == 200
    assert r.headers["content-type"] == "image/svg+xml"
    assert r.headers["cache-control"] == "no-store"
    assert r.text.startswith("<svg") and "<script" not in r.text


# --- Code ersetzen ---


def test_ersetzen_beendet_sitzungen_mit_dem_alten_code(app, elw, melder, melder2, beobachter):
    alt = code("melder")
    with elw.websocket_connect("/api/ws/elw"), TestClient(app) as melder_mit_elw_code:
        login(melder_mit_elw_code, "melder", code("elw"))
        r = elw.post("/api/zugang/melder/ersetzen")
        assert r.status_code == 200
        neu = code("melder")
        assert neu != alt and {z["rolle"]: z["link"] for z in r.json()}["melder"].endswith(f"#z={neu}")
        assert melder.get("/api/auth/me").status_code == 401
        assert melder2.post("/api/messages", json=NACHRICHT).status_code == 401
        # Andere Codes bleiben gültig
        assert beobachter.get("/api/auth/me").status_code == 200
        assert melder_mit_elw_code.get("/api/auth/me").status_code == 200
        assert elw.get("/api/auth/me").status_code == 200
    with TestClient(app) as c:
        assert login(c, "melder", alt).status_code == 403
        assert login(c, "melder", neu).status_code == 200
    with new_session() as db:
        ersetzt = db.query(Zugang).filter(Zugang.code == alt).one()
        elw_anmeldung = db.query(Anmeldung).filter(Anmeldung.rolle == Rolle.ELW).one()
        assert ersetzt.ersetzt_at is not None and ersetzt.ersetzt_von_anmeldung_id == elw_anmeldung.id


def test_ersetzen_trennt_den_live_kanal(app, elw, beobachter, melder):
    with beobachter.websocket_connect("/api/ws/elw") as ws:
        elw.post("/api/zugang/beobachter/ersetzen")
        with pytest.raises(WebSocketDisconnect):
            ws.receive_json()


def test_eigene_sitzung_bleibt_und_haengt_am_neuen_code(elw):
    alt = code("elw")
    assert elw.post("/api/zugang/elw/ersetzen").status_code == 200
    assert elw.get("/api/auth/me").status_code == 200
    with new_session() as db:
        neu = db.query(Zugang).filter(Zugang.rolle == Rolle.ELW, Zugang.ersetzt_at.is_(None)).one()
        assert neu.code != alt and db.query(Anmeldung).one().zugang_id == neu.id
    elw.post("/api/zugang/elw/ersetzen")  # ein zweites Ersetzen beendet sie weiterhin nicht
    assert elw.get("/api/auth/me").status_code == 200


def test_ersetzen_laesst_abgemeldete_in_ruhe(app, elw, melder, monkeypatch):
    melder.post("/api/auth/logout")
    with new_session() as db:
        abgemeldet_at = db.query(Anmeldung).filter(Anmeldung.rolle == Rolle.MELDER).one().abgemeldet_at
    verworfen = []
    monkeypatch.setattr(zugang_service.ablage, "verwerfen", verworfen.append)
    elw.post("/api/zugang/melder/ersetzen")
    with new_session() as db:
        assert db.query(Anmeldung).filter(Anmeldung.rolle == Rolle.MELDER).one().abgemeldet_at == abgemeldet_at
    assert verworfen == []


def test_ersetzen_nur_fuer_elw(melder, beobachter):
    assert melder.post("/api/zugang/melder/ersetzen").status_code == 403
    assert beobachter.post("/api/zugang/beobachter/ersetzen").status_code == 403


def test_ersetzen_verwirft_nicht_abgesendete_aufnahmen(elw, melder, monkeypatch):
    verworfen = []
    monkeypatch.setattr(zugang_service.ablage, "verwerfen", verworfen.append)
    elw.post("/api/zugang/melder/ersetzen")
    with new_session() as db:
        assert verworfen == [db.query(Anmeldung).filter(Anmeldung.rolle == Rolle.MELDER).one().id]


# --- Fehlversuche ---


def test_fehlversuche_grenze_und_ablauf():
    jetzt = [0.0]
    f = Fehlversuche(grenze=3, fenster=60, sperre=60, uhr=lambda: jetzt[0])
    assert [f.zaehle() for _ in range(4)] == [False, False, False, True]
    jetzt[0] = 59
    assert f.zaehle()  # Sperre läuft noch
    jetzt[0] = 61
    assert not f.zaehle()


def test_fehlversuche_zaehlen_nur_im_fenster():
    jetzt = [0.0]
    f = Fehlversuche(grenze=2, fenster=10, uhr=lambda: jetzt[0])
    for t in (0, 5, 11, 16):  # nie mehr als zwei innerhalb von 10 s
        jetzt[0] = t
        assert not f.zaehle()


def test_fehlversuche_standard_20_je_minute_dann_eine_minute_sperre():
    jetzt = [0.0]
    f = Fehlversuche(uhr=lambda: jetzt[0])
    assert not any(f.zaehle() for _ in range(20))
    jetzt[0] = 60  # die ersten 20 liegen genau eine Minute zurück und zählen nicht mehr
    assert not f.zaehle()

    g = Fehlversuche(uhr=lambda: jetzt[0])
    assert [g.zaehle() for _ in range(21)][-2:] == [False, True]
    jetzt[0] = 119.9
    assert g.zaehle()
    jetzt[0] = 120
    assert not g.zaehle()


def test_nach_der_grenze_429_aber_gueltige_codes_kommen_durch(app):
    app.state.fehlversuche = Fehlversuche(grenze=2)
    with TestClient(app) as c:
        assert [login(c, "melder", "falsch").status_code for _ in range(3)] == [403, 403, 429]
        assert c.get("/api/auth/funktionen", headers={"X-Meldi-Zugang": "falsch"}).status_code == 429
        assert login(c, "melder", code("melder")).status_code == 200


def test_falsche_ansicht_zaehlt_nicht_als_fehlversuch(app):
    app.state.fehlversuche = Fehlversuche(grenze=1)
    with TestClient(app) as c:
        assert [login(c, "elw", code("melder")).status_code for _ in range(3)] == [403, 403, 403]


def test_ohne_aktiven_einsatz_zaehlt_kein_fehlversuch(app):
    app.state.fehlversuche = Fehlversuche(grenze=1)
    with new_session() as db:
        db.query(Einsatz).update({Einsatz.ende: utcnow()})
        db.commit()
    with TestClient(app) as c:
        assert [login(c, "melder", "egal").status_code for _ in range(3)] == [403, 403, 403]


# --- Startfenster ---


@pytest.fixture
def starter_token(monkeypatch):
    monkeypatch.setenv("MELDI_STARTER_TOKEN", "starter-geheim")
    monkeypatch.setenv("MELDI_ADRESSE", "https://192.168.8.10")
    get_settings.cache_clear()
    return "starter-geheim"


def test_starter_ohne_token_nicht_vorhanden(app, monkeypatch):
    monkeypatch.delenv("MELDI_STARTER_TOKEN", raising=False)
    get_settings.cache_clear()
    with TestClient(app) as c:
        assert c.get("/api/zugang/starter").status_code == 404
        assert c.get("/api/zugang/starter", headers={"X-Meldi-Starter": ""}).status_code == 404


def test_starter_mit_falschem_token(app, starter_token):
    with TestClient(app) as c:
        assert c.get("/api/zugang/starter").status_code == 404
        assert c.get("/api/zugang/starter", headers={"X-Meldi-Starter": "falsch"}).status_code == 404


def test_starter_liefert_melder_und_elw_link(app, starter_token):
    with TestClient(app) as c:
        r = c.get("/api/zugang/starter", headers={"X-Meldi-Starter": starter_token})
    assert r.json() == {
        "melder": f"https://192.168.8.10/melder/#z={code('melder')}",
        "elw": f"https://192.168.8.10/elw/#z={code('elw')}",
    }


def test_starter_liefert_die_links_auch_ohne_oeffentliche_adresse(app, monkeypatch):
    """„Im Browser öffnen“ braucht den ELW-Code, nimmt aber nur Pfad und Fragment (`prozesse.oeffnen_ziel`)."""
    monkeypatch.setenv("MELDI_STARTER_TOKEN", "starter-geheim")
    _ohne_adresse(monkeypatch)
    with TestClient(app) as c:
        r = c.get("/api/zugang/starter", headers={"X-Meldi-Starter": "starter-geheim"})
    assert r.status_code == 200
    assert r.json()["elw"].endswith(f"/elw/#z={code('elw')}")


# --- Codes je Einsatz ---


def test_neuer_einsatz_bekommt_neue_codes(app):
    alt = {r: code(r) for r in ("melder", "beobachter", "elw")}
    with new_session() as db:
        neuer_einsatz(db, "Zweiter Einsatz")
    neu = {r: code(r) for r in ("melder", "beobachter", "elw")}
    assert not set(alt.values()) & set(neu.values())
    assert len({*neu.values()}) == 3 and all(len(c) == 22 for c in neu.values())
    with TestClient(app) as c:
        assert login(c, "melder", alt["melder"]).status_code == 403


def test_alte_datenbank_bekommt_codes_beim_start(tmp_path, monkeypatch):
    monkeypatch.setenv("MELDI_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("MELDI_EINSATZ_KENNUNG", "alt")
    monkeypatch.setenv("MELDI_EINSATZ_BEZEICHNUNG", "Alter Einsatz")
    get_settings.cache_clear()
    try:
        with TestClient(create_app()):
            pass
        db_datei = tmp_path / "einsaetze" / "alt" / "meldi.db"
        with sqlite3.connect(db_datei) as conn:
            conn.execute("DELETE FROM zugang")  # wie vor Migration 0006
        with TestClient(create_app()) as c:
            with sqlite3.connect(db_datei) as conn:  # vor login_daten, das selbst Codes anlegen würde
                assert conn.execute("SELECT count(*) FROM zugang WHERE ersetzt_at IS NULL").fetchone()[0] == 3
            assert c.post("/api/auth/login", json=login_daten("A", "elw", "ELW")).status_code == 200
    finally:
        get_settings.cache_clear()


def test_ohne_startfenster_bekommt_der_aktive_einsatz_codes(app):
    with new_session() as db:
        db.query(Zugang).delete()
        db.commit()
    with TestClient(app), new_session() as db:
        assert db.query(Zugang).count() == 3
