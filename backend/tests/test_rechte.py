"""Rechte je Endpunkt und Rolle, außerdem Einsatzgrenzen, abgelaufene Sitzungen und Gleichzeitigkeit."""

import importlib
import logging
import pkgutil
import threading
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from datetime import timedelta

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from starlette.routing import WebSocketRoute
from starlette.websockets import WebSocketDisconnect

import app.api
from app.api.deps import eigene_herkunft
from app.config import get_settings
from app.db import new_session, utcnow
from app.models import Anmeldung, Einsatz, Nachricht
from app.schemas.message import NachrichtCreate
from app.services import message_service
from app.services.seed import neuer_einsatz
from tests.conftest import login_daten

ALLE = {"ohne", "melder", "elw", "beobachter"}
ANGEMELDET = {"melder", "elw", "beobachter"}
MELDEN = {"melder", "elw"}
LESEN = {"elw", "beobachter"}
ELW = {"elw"}

# Neuer Endpunkt? Hier eintragen, sonst scheitert test_jeder_endpunkt_steht_in_der_matrix.
MATRIX: dict[tuple[str, str], set[str]] = {
    ("GET", "/api/health"): ALLE,
    ("GET", "/api/auth/funktionen"): ANGEMELDET,  # vor der Anmeldung nur mit Code, siehe test_zugang.py
    ("POST", "/api/auth/login"): ALLE,
    ("GET", "/api/auth/me"): ANGEMELDET,
    ("POST", "/api/auth/logout"): ANGEMELDET,
    ("GET", "/api/auth/anmeldungen"): ELW,
    ("POST", "/api/messages"): MELDEN,
    ("GET", "/api/messages"): ANGEMELDET,
    ("GET", "/api/messages/{nachricht_id}"): LESEN,
    ("GET", "/api/messages/{nachricht_id}/audit"): LESEN,
    ("PUT", "/api/messages/{nachricht_id}/status"): ELW,
    ("GET", "/api/messages/{nachricht_id}/anhaenge/{anhang_id}"): LESEN,
    ("POST", "/api/speech/transcribe"): MELDEN,
    ("GET", "/api/technik"): ELW,
    ("POST", "/api/uploads/foto"): MELDEN,
    ("GET", "/api/zugang"): MELDEN,
    ("GET", "/api/zugang/{rolle}/qr.svg"): MELDEN,  # mit rolle=melder, die übrigen Codes zeigt nur das ELW
    ("POST", "/api/zugang/{rolle}/ersetzen"): ELW,
}
# Passen nicht ins Rollenschema: nur mit dem Token des Startfensters, sonst 404 (test_zugang.py).
NUR_STARTER = {("GET", "/api/zugang/starter")}
WEBSOCKETS: dict[str, set[str]] = {"/api/ws/elw": LESEN}

FUNKTION = {"melder": "EA Brand", "elw": "ELW", "beobachter": None}
NACHRICHT = {"an": "ELW", "inhalt": "Lage stabil"}


def _anmelden(c: TestClient, name: str, rolle: str) -> TestClient:
    r = c.post("/api/auth/login", json=login_daten(name, rolle, FUNKTION[rolle]))
    assert r.status_code == 200, r.text
    return c


@pytest.fixture
def client_als(app):
    def erstelle(rolle: str) -> TestClient:
        c = TestClient(app)
        return c if rolle == "ohne" else _anmelden(c, f"Person {rolle}", rolle)

    return erstelle


@pytest.fixture
def nachricht_id(melder) -> int:
    return melder.post("/api/messages", json=NACHRICHT).json()["id"]


def test_jeder_endpunkt_steht_in_der_matrix():
    # Alle Router-Module, damit auch ein neues Modul auffällt, das noch nirgends eingebunden ist.
    module = [importlib.import_module(f"app.api.{m.name}") for m in pkgutil.iter_modules(app.api.__path__)]
    routen = [r for m in module if hasattr(m, "router") for r in m.router.routes]
    vorhanden = {(m, r.path) for r in routen if isinstance(r, APIRoute) for m in r.methods}
    assert vorhanden == set(MATRIX) | NUR_STARTER
    assert {r.path for r in routen if isinstance(r, WebSocketRoute)} == set(WEBSOCKETS)


@pytest.mark.parametrize("rolle", sorted(ALLE))
@pytest.mark.parametrize(("methode", "pfad"), sorted(MATRIX), ids=lambda x: x.replace("/api/", ""))
def test_rechtematrix(client_als, nachricht_id, methode, pfad, rolle):
    url = pfad.format(nachricht_id=nachricht_id, anhang_id=999, rolle="melder")
    status = client_als(rolle).request(methode, url).status_code
    if rolle in MATRIX[methode, pfad]:
        assert status not in (401, 403)  # 404 oder 422 sind hier richtig: Die Anfrage ist bewusst leer
    else:
        assert status == (401 if rolle == "ohne" else 403)


@pytest.mark.parametrize("rolle", sorted(ALLE))
def test_nur_starter_ohne_token_unsichtbar(client_als, rolle):
    for methode, pfad in NUR_STARTER:
        assert client_als(rolle).request(methode, pfad).status_code == 404


@pytest.mark.parametrize("rolle", sorted(ALLE))
@pytest.mark.parametrize("pfad", ["/zertifikat", "/zertifikat/meldi-root.crt", "/api/zugang/zertifikat", "/api/zugang/zertifikat/qr.svg"])
def test_keine_zertifikatsseite_mehr(client_als, rolle, pfad):
    """Meldi verteilt kein Root-Zertifikat mehr: HTTPS macht ein Reverse Proxy, die Handys brauchen nichts zu installieren."""
    r = client_als(rolle).get(pfad)
    if pfad.startswith("/api/"):
        assert r.status_code in (401, 403, 404, 422)
    else:
        assert r.status_code == 404
    assert b"Zertifikat laden" not in r.content and b"BEGIN CERTIFICATE" not in r.content


@pytest.mark.parametrize("code_rolle", ["elw", "beobachter"])
def test_melder_zeigt_nur_den_melder_code(client_als, code_rolle):
    assert client_als("melder").get(f"/api/zugang/{code_rolle}/qr.svg").status_code == 403
    assert client_als("elw").get(f"/api/zugang/{code_rolle}/qr.svg").status_code == 200


@pytest.mark.parametrize("rolle", sorted(ALLE))
@pytest.mark.parametrize("pfad", sorted(WEBSOCKETS))
def test_rechtematrix_websocket(client_als, pfad, rolle):
    c = client_als(rolle)
    if rolle in WEBSOCKETS[pfad]:
        with c.websocket_connect(pfad):
            pass
    else:
        with pytest.raises(WebSocketDisconnect), c.websocket_connect(pfad):
            pass


# --- Einsatzgrenzen ---


@pytest.fixture
def anderer_einsatz(app, elw, nachricht_id):
    """Bisheriger Einsatz mit Nachricht, danach ein neuer Einsatz mit eigener ELW-Anmeldung."""
    with new_session() as db:
        neuer_einsatz(db, "Zweiter Einsatz")
    return _anmelden(TestClient(app), "ELW Zwei", "elw")


@pytest.mark.parametrize(
    ("methode", "pfad"),
    [("GET", ""), ("GET", "/audit"), ("PUT", "/status"), ("GET", "/anhaenge/1")],
)
def test_kein_zugriff_ueber_die_einsatzgrenze(anderer_einsatz, nachricht_id, methode, pfad):
    r = anderer_einsatz.request(
        methode, f"/api/messages/{nachricht_id}{pfad}", json={"status": "erledigt"} if methode == "PUT" else None
    )
    assert r.status_code == 404


def test_liste_nur_aus_dem_eigenen_einsatz(anderer_einsatz):
    assert anderer_einsatz.get("/api/messages").json() == []


def test_live_nur_aus_dem_eigenen_einsatz(elw, anderer_einsatz):
    """elw gehört zum alten Einsatz, anderer_einsatz meldet in den neuen."""
    with elw.websocket_connect("/api/ws/elw") as ws:
        anderer_einsatz.post("/api/messages", json={**NACHRICHT, "inhalt": "Zweiter Einsatz"})
        n = elw.post("/api/messages", json={**NACHRICHT, "inhalt": "Erster Einsatz"}).json()
        event = ws.receive_json()
    assert event["nachricht"]["id"] == n["id"]


# --- Abgelaufene Sitzung ---


def _ablaufen_lassen(*, name: str | None = None) -> None:
    with new_session() as db:
        for a in db.query(Anmeldung).all():
            if name is None or a.user.name == name:
                a.gueltig_bis = utcnow() - timedelta(minutes=1)
        db.commit()


def test_abgelaufene_sitzung_wird_abgewiesen(melder, elw):
    _ablaufen_lassen()
    assert melder.get("/api/auth/me").status_code == 401
    assert melder.post("/api/messages", json=NACHRICHT).status_code == 401
    assert elw.get("/api/messages").status_code == 401
    with pytest.raises(WebSocketDisconnect), elw.websocket_connect("/api/ws/elw"):
        pass


# --- Live-Kanal nach dem Ende der Anmeldung (F1) ---


def test_live_kanal_endet_mit_abmeldung(elw, melder):
    with elw.websocket_connect("/api/ws/elw") as ws:
        elw.post("/api/auth/logout")
        melder.post("/api/messages", json=NACHRICHT)
        with pytest.raises(WebSocketDisconnect):
            ws.receive_json()


def test_live_kanal_endet_mit_neuer_anmeldung(elw, melder):
    with elw.websocket_connect("/api/ws/elw") as ws:
        _anmelden(elw, "Anderer Name", "elw")
        melder.post("/api/messages", json=NACHRICHT)
        with pytest.raises(WebSocketDisconnect):
            ws.receive_json()


def test_live_kanal_endet_mit_ablauf(elw, beobachter, melder):
    with elw.websocket_connect("/api/ws/elw") as ws, beobachter.websocket_connect("/api/ws/elw") as ws2:
        _ablaufen_lassen(name="ELW")
        melder.post("/api/messages", json=NACHRICHT)
        assert ws2.receive_json()["type"] == "nachricht.neu"  # gültige Anmeldungen laufen weiter
        with pytest.raises(WebSocketDisconnect):
            ws.receive_json()


# --- Gleichzeitigkeit ---


def _parallel(aufgabe, anzahl: int) -> list:
    start = threading.Barrier(anzahl)

    def lauf(i: int):
        start.wait()
        return aufgabe(i)

    with ThreadPoolExecutor(anzahl) as pool:
        return list(pool.map(lauf, range(anzahl)))


def _melde(anmeldung_id: int, inhalt: str, sende_id: str | None = None) -> tuple[int, bool]:
    with new_session() as db:
        ergebnis = message_service.create_nachricht(
            db, db.get(Anmeldung, anmeldung_id), NachrichtCreate(an="ELW", inhalt=inhalt, sende_id=sende_id)
        )
        return ergebnis.nachricht.lfd_nr, ergebnis.neu


def _anmeldung_id() -> int:
    with new_session() as db:
        return db.query(Anmeldung).one().id


def test_parallele_meldungen_bekommen_lueckenlose_nummern(melder):
    aid = _anmeldung_id()
    nummern = _parallel(lambda i: _melde(aid, f"Meldung {i}")[0], 12)
    assert sorted(nummern) == list(range(1, 13))
    with new_session() as db:
        einsatz = db.query(Einsatz).filter(Einsatz.ende.is_(None)).one()
        assert einsatz.naechste_lfd_nr == 13


def test_parallele_gleiche_sende_id_ergibt_eine_nachricht(melder):
    aid = _anmeldung_id()
    ergebnisse = _parallel(lambda _: _melde(aid, "Einmal bitte", "a" * 32), 8)
    assert sum(neu for _, neu in ergebnisse) == 1
    assert {nr for nr, _ in ergebnisse} == {1}
    with new_session() as db:
        assert db.query(Nachricht).count() == 1


# --- Herkunft des Live-Kanals ---
# Das Sitzungs-Cookie allein reicht nicht: Ein anderer Dienst derselben Domain schickte es im Browser mit.


def _herkunft(monkeypatch, host: str | None, origin: str | None, adresse: str | None) -> dict[str, str]:
    """Setzt MELDI_ADRESSE und gibt die Header des Verbindungsaufbaus zurück. None lässt den Header bzw. Wert weg."""
    if adresse is None:
        monkeypatch.delenv("MELDI_ADRESSE", raising=False)
    else:
        monkeypatch.setenv("MELDI_ADRESSE", adresse)
    get_settings.cache_clear()
    return {name: wert for name, wert in (("Host", host), ("Origin", origin)) if wert is not None}


MIT_PORT = "https://meldi.beispiel.org:8443"
OEFFENTLICH = "https://meldi.beispiel.org"


@pytest.mark.parametrize(
    ("host", "origin", "adresse"),
    [
        pytest.param(None, None, None, id="ohne-origin"),
        pytest.param("testserver", "http://testserver", None, id="origin-gleich-host"),
        pytest.param("meldi.beispiel.org:443", "https://meldi.beispiel.org", None, id="host-mit-443"),
        pytest.param("testserver:80", "http://testserver", None, id="host-mit-80"),
        pytest.param("localhost:5173", "http://localhost:5173", None, id="npm-run-dev"),
        pytest.param("192.168.8.10:8443", "https://192.168.8.10:8443", None, id="lan-test"),
        pytest.param("[::1]:8000", "http://[::1]:8000", None, id="ipv6"),
        pytest.param("Meldi.Beispiel.ORG", "https://meldi.beispiel.org", None, id="schreibweise-host"),
        pytest.param("meldi.beispiel.org", "https://MELDI.Beispiel.org", None, id="schreibweise-origin"),
        pytest.param("meldi.beispiel.org", MIT_PORT, MIT_PORT, id="proxy-streicht-port"),
        pytest.param("127.0.0.1:8000", OEFFENTLICH, f"{OEFFENTLICH}/", id="adresse-statt-host"),
    ],
)
def test_live_kanal_nimmt_eigene_herkunft_an(elw, monkeypatch, host, origin, adresse):
    kopf = _herkunft(monkeypatch, host, origin, adresse)
    with elw.websocket_connect("/api/ws/elw", headers=kopf) as ws:
        assert elw.post("/api/messages", json=NACHRICHT).status_code == 201
        assert ws.receive_json()["type"] == "nachricht.neu"


@pytest.mark.parametrize(
    ("host", "origin", "adresse"),
    [
        pytest.param("meldi.beispiel.org", "https://andere.beispiel.org", None, id="andere-subdomain"),
        pytest.param("testserver:8000", "http://testserver:9000", None, id="anderer-port"),
        pytest.param("testserver", "http://testserver:8000", None, id="port-nur-im-origin"),
        pytest.param("testserver", "null", None, id="null"),
        pytest.param("testserver", "", None, id="leer"),
        pytest.param("testserver", "http://[", None, id="nicht-lesbar"),
        pytest.param("testserver", "http://testserver:abc", None, id="port-keine-zahl"),
        pytest.param("testserver", "http://testserver:99999", None, id="port-zu-gross"),
        pytest.param("[", "http://testserver", None, id="host-nicht-lesbar"),
        pytest.param("testserver", "https://testserver.boese.example", None, id="host-nur-teil-des-namens"),
        pytest.param("testserver", "file://testserver", None, id="schema-file"),
        pytest.param("testserver", "testserver", None, id="ohne-schema"),
        pytest.param("testserver", "http://meldi.beispiel.org", OEFFENTLICH, id="adresse-http-statt-https"),
        pytest.param("testserver", "https://meldi.beispiel.org:9000", MIT_PORT, id="adresse-anderer-port"),
        pytest.param("testserver", "https://andere.beispiel.org", OEFFENTLICH, id="adresse-andere-subdomain"),
        pytest.param("testserver", "https://boese.example", "http://[", id="adresse-nicht-lesbar"),
    ],
)
def test_live_kanal_lehnt_fremde_herkunft_ab(elw, monkeypatch, host, origin, adresse):
    kopf = _herkunft(monkeypatch, host, origin, adresse)
    with pytest.raises(WebSocketDisconnect) as abbruch, elw.websocket_connect("/api/ws/elw", headers=kopf):
        pass
    assert abbruch.value.code == 1008


def test_abgelehnte_herkunft_steht_im_log(elw, monkeypatch, caplog):
    caplog.set_level(logging.WARNING)
    kopf = _herkunft(monkeypatch, None, "https://boese.example", None)
    with pytest.raises(WebSocketDisconnect), elw.websocket_connect("/api/ws/elw", headers=kopf):
        pass
    erwartet = "Live-Kanal abgelehnt: Origin 'https://boese.example' passt nicht zu Host 'testserver'"
    assert ("WARNING", erwartet) in [(r.levelname, r.getMessage()) for r in caplog.records]


# Direkt an der Funktion: Fälle, die der TestClient nicht erzeugen kann (er setzt immer einen Host).


@pytest.mark.parametrize(
    ("adresse", "origin"),
    [
        ("https://meldi.beispiel.org:443", "https://meldi.beispiel.org"),
        ("https://Meldi.Beispiel.org", "https://meldi.beispiel.org"),
        ("http://meldi.beispiel.org", "http://meldi.beispiel.org:80"),
    ],
)
def test_adresse_wird_wie_der_host_verglichen(monkeypatch, adresse, origin):
    _herkunft(monkeypatch, None, None, adresse)
    assert eigene_herkunft(SimpleNamespace(headers={"origin": origin, "host": "testserver"})) is True


@pytest.mark.parametrize(
    ("origin", "host"),
    [
        ("https://testserver", "testserver:80"),
        ("http://testserver:0", "testserver"),
        ("https://testserver", None),
        ("http://none", None),
        ("http://xxxx", None),
    ],
)
def test_fremder_port_und_fehlender_host_werden_abgelehnt(monkeypatch, origin, host):
    _herkunft(monkeypatch, None, None, None)
    kopf = {"origin": origin} | ({"host": host} if host else {})
    assert eigene_herkunft(SimpleNamespace(headers=kopf)) is False
