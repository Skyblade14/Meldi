"""ELW-Zugang per Passwort: Anmeldung, Sperre, neues Passwort, Update von Stand 0008, kein ELW-Code im Browser.

`app.passwort` wird erst in den Helfern importiert, damit jeder Test für sich scheitert.
"""

import hashlib
import io
import json
import logging
import unicodedata

import pytest
from alembic import command
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import text
from starlette.websockets import WebSocketDisconnect

from app.config import get_settings
from app.db import get_engine, init_engine, new_session, utcnow
from app.main import create_app
from app.migrations import alembic_config
from app.models import Anmeldung, Einsatz, Rolle, Zugang
from tests.conftest import code, login_daten

PASSWORT = "Löschzug-Geheim 2026"
NEUES = "Tanklöschfahrzeug 44"
FALSCH = "Falsch-Vertraulich 77"
NACHRICHT = {"an": "ELW", "inhalt": "Lage stabil"}

NICHT_GESETZT = (
    "Es ist noch kein ELW-Passwort gesetzt. Am Server mit »meldi passwort« oder im Startfenster setzen."
)
IST_FALSCH = "Das ELW-Passwort ist falsch."
GESPERRT = "Zu viele Versuche. Bitte in einer Minute erneut versuchen."
KEIN_EINSATZ = "Kein aktiver Einsatz – bitte im ELW das Startfenster prüfen"
KEIN_QR = "Für das ELW gibt es keinen QR-Code. Weitere Plätze melden sich mit dem ELW-Passwort an."


def setze(passwort: str = PASSWORT) -> None:
    """Wie `meldi passwort` oder das Startfenster: schreibt nur die Datei, der Server läuft dabei weiter."""
    from app import passwort as elw_passwort

    elw_passwort.setze(get_settings().data_dir, passwort)


def bremse_mit_uhr(app) -> list[float]:
    from app.passwort import Passwortbremse

    jetzt = [1000.0]
    app.state.passwort_bremse = Passwortbremse(uhr=lambda: jetzt[0])
    return jetzt


def daten(passwort: str, name: str = "Platz Zwei", rolle: str = "elw", funktion: str | None = "ELW") -> dict:
    return {"name": name, "rolle": rolle, "funktion": funktion, "passwort": passwort}


def login(c: TestClient, passwort: str = PASSWORT, **kw):
    return c.post("/api/auth/login", json=daten(passwort, **kw))


def anzahl_anmeldungen() -> int:
    with new_session() as db:
        return db.query(Anmeldung).count()


def einsatz_beenden() -> None:
    with new_session() as db:
        db.query(Einsatz).update({Einsatz.ende: utcnow()})
        db.commit()


@pytest.fixture
def platz(app):
    """Weiterer ELW-Platz, mit dem Passwort angemeldet."""
    setze()
    with TestClient(app) as c:
        r = login(c)
        assert r.status_code == 200, r.text
        yield c


# --- 1: Anmeldung mit dem richtigen Passwort ---


def test_richtiges_passwort_meldet_als_elw_an(app):
    from app import passwort as elw_passwort

    setze()
    with TestClient(app) as c:
        r = login(c)
        assert r.status_code == 200, r.text
        me = r.json()
        assert (me["name"], me["rolle"], me["funktion"], me["einsatz"]) == ("Platz Zwei", "elw", "ELW", "Test-Einsatz")
        assert "httponly" in r.headers["set-cookie"].lower() and "samesite=strict" in r.headers["set-cookie"].lower()
        assert c.get("/api/auth/me").json()["rolle"] == "elw"
        assert c.get("/api/messages").status_code == 200
        assert [a["name"] for a in c.get("/api/auth/anmeldungen").json()] == ["Platz Zwei"]
        with c.websocket_connect("/api/ws/elw"):
            pass
    with new_session() as db:
        anmeldung = db.query(Anmeldung).one()
        assert anmeldung.rolle == Rolle.ELW and anmeldung.zugang_id is None
        assert anmeldung.passwort_stand == elw_passwort.stand(get_settings().data_dir)
        assert len(anmeldung.passwort_stand) == 32


@pytest.mark.parametrize(
    ("gesetzt", "eingegeben"), [("NFC", "NFD"), ("NFD", "NFC")], ids=["eingabe-zerlegt", "gesetzt-zerlegt"]
)
def test_umlaute_kommen_von_jedem_geraet_gleich_an(app, gesetzt, eingegeben):
    zerlegt = unicodedata.normalize("NFD", PASSWORT)
    assert zerlegt != PASSWORT
    setze(unicodedata.normalize(gesetzt, PASSWORT))
    with TestClient(app) as c:
        assert login(c, unicodedata.normalize(eingegeben, PASSWORT)).status_code == 200


def test_leerzeichen_im_passwort_zaehlen_mit(app):
    setze(f"  {PASSWORT}  ")
    with TestClient(app) as c:
        r = login(c, PASSWORT)
        assert r.status_code == 403 and r.json() == {"detail": IST_FALSCH}
        assert login(c, f"  {PASSWORT}  ").status_code == 200


def test_richtiges_passwort_ohne_aktiven_einsatz(app):
    setze()
    einsatz_beenden()
    with TestClient(app) as c:
        r = login(c, FALSCH)  # erst das Passwort, dann der Einsatz
        assert r.status_code == 403 and r.json() == {"detail": IST_FALSCH}
        r = login(c)
        assert r.status_code == 403 and r.json() == {"detail": KEIN_EINSATZ}
    assert anzahl_anmeldungen() == 0


# --- 2: Falsches Passwort ---


@pytest.mark.parametrize("falsch", [FALSCH, PASSWORT.upper(), f"{PASSWORT} "], ids=["anderes", "gross", "leerzeichen"])
def test_falsches_passwort_wird_mit_403_abgewiesen_und_die_sitzung_bleibt(melder, falsch):
    setze()
    vorher = anzahl_anmeldungen()
    r = login(melder, falsch)
    assert r.status_code == 403  # nicht 401: Das Frontend hielte das für eine abgelaufene Sitzung
    assert r.json() == {"detail": IST_FALSCH}
    assert "set-cookie" not in r.headers
    assert melder.get("/api/auth/me").json()["rolle"] == "melder"
    assert anzahl_anmeldungen() == vorher


def test_passwort_anmeldung_beendet_die_bisherige_erst_bei_erfolg(melder):
    setze()
    assert login(melder).status_code == 200
    assert melder.get("/api/auth/me").json()["rolle"] == "elw"
    with new_session() as db:
        status = {a.rolle.value: a.abgemeldet_at is not None for a in db.query(Anmeldung).all()}
    assert status == {"melder": True, "elw": False}


# --- 3: Kein Passwort gesetzt ---


def test_ohne_gesetztes_passwort_403_mit_hinweis_und_nie_429(app):
    with TestClient(app) as c:
        for _ in range(10):
            r = login(c)
            assert r.status_code == 403 and r.json() == {"detail": NICHT_GESETZT}
        assert anzahl_anmeldungen() == 0
        setze()
        assert login(c).status_code == 200  # die Versuche davor haben nicht gezählt


def test_kaputte_passwortdatei_heisst_kein_passwort(app):
    setze()
    (get_settings().data_dir / "elw-passwort.json").write_text("{kaputt", encoding="utf-8")
    with TestClient(app) as c:
        r = login(c)
        assert r.status_code == 403 and r.json() == {"detail": NICHT_GESETZT}


# --- 4: Sperre ---


def test_nach_fuenf_versuchen_auch_das_richtige_passwort_429(app):
    setze()
    jetzt = bremse_mit_uhr(app)
    with TestClient(app) as c:
        antworten = [login(c, FALSCH) for _ in range(5)]
        assert [r.status_code for r in antworten] == [403] * 5
        r = login(c)
        assert r.status_code == 429 and r.json() == {"detail": GESPERRT}
        assert "set-cookie" not in r.headers
        assert login(c, FALSCH).status_code == 429
        # Der Absender kommt aus der Verbindung. Ein selbst gesetzter Header hebt die Sperre nicht auf.
        assert c.post(
            "/api/auth/login", json=daten(PASSWORT), headers={"X-Forwarded-For": "192.168.8.99"}
        ).status_code == 429
        assert anzahl_anmeldungen() == 0

        jetzt[0] += 30
        assert login(c).status_code == 429
        jetzt[0] += 29  # 59 s nach den Versuchen
        assert login(c).status_code == 429
        jetzt[0] += 2  # 61 s: Versuche während der Sperre haben sie nicht verlängert
        assert login(c).status_code == 200


def test_die_sperre_trifft_nur_den_absender_und_nur_das_passwort(app, elw, melder):
    setze()
    bremse_mit_uhr(app)
    with TestClient(app) as gesperrt, TestClient(app, client=("192.168.8.51", 1)) as anderer:
        assert [login(gesperrt, FALSCH).status_code for _ in range(5)] == [403] * 5
        assert login(gesperrt).status_code == 429
        assert login(anderer).status_code == 200
        assert gesperrt.post("/api/auth/login", json=login_daten("M", "melder", "EA Brand")).status_code == 200
        assert gesperrt.post("/api/auth/login", json=login_daten("Start", "elw", "ELW")).status_code == 200
        assert gesperrt.get("/api/messages").status_code == 200  # bestehende Anmeldungen laufen weiter
    assert elw.get("/api/auth/me").status_code == 200
    assert melder.get("/api/auth/me").status_code == 200


def test_die_sperre_gilt_auch_ohne_eigene_uhr(app):
    """Die Bremse, die der Server selbst anlegt."""
    setze()
    with TestClient(app) as c:
        assert [login(c, FALSCH).status_code for _ in range(5)] == [403] * 5
        assert login(c).status_code == 429


def test_richtiges_passwort_vergisst_die_versuche(app):
    setze()
    bremse_mit_uhr(app)
    with TestClient(app) as c:
        for _ in range(2):
            assert [login(c, FALSCH).status_code for _ in range(4)] == [403] * 4
            assert login(c).status_code == 200


# --- 5: Ungültige Anfragen ---


@pytest.mark.parametrize("rolle", ["melder", "beobachter"])
def test_passwort_gilt_nur_fuer_die_rolle_elw(app, rolle):
    setze()
    with TestClient(app) as c:
        r = login(c, rolle=rolle, funktion=None if rolle == "beobachter" else "EA Brand")
        assert r.status_code == 422
        assert c.get("/api/auth/me").status_code == 401 and anzahl_anmeldungen() == 0
        assert login(c).status_code == 200  # Gegenprobe: Mit der Rolle elw geht dasselbe Passwort


@pytest.mark.parametrize(
    "felder",
    [{"passwort": PASSWORT, "zugang": "elw-code"}, {}, {"passwort": ""}, {"passwort": "x" * 129}],
    ids=["beide", "keins", "leer", "129-zeichen"],
)
def test_genau_ein_nachweis_in_den_grenzen(app, felder):
    setze()
    if "zugang" in felder:
        felder = {**felder, "zugang": code("elw")}
    with TestClient(app) as c:
        r = c.post("/api/auth/login", json={"name": "A", "rolle": "elw", "funktion": "ELW", **felder})
        assert r.status_code == 422
        assert c.get("/api/auth/me").status_code == 401 and anzahl_anmeldungen() == 0
        assert login(c).status_code == 200  # Gegenprobe: Genau das Passwort allein geht


def test_128_zeichen_gehen(app):
    setze("x" * 128)
    with TestClient(app) as c:
        assert login(c, "y" * 128).status_code == 403
        assert login(c, "x" * 128).status_code == 200


# --- 6: Neues Passwort ---


@pytest.mark.parametrize("neu", [NEUES, PASSWORT], ids=["anderes", "dasselbe-noch-einmal"])
def test_neues_passwort_beendet_nur_die_anmeldungen_mit_dem_alten(platz, elw, melder, beobachter, neu):
    assert "Platz Zwei" in [a["name"] for a in elw.get("/api/auth/anmeldungen").json()]
    setze(neu)
    assert platz.get("/api/auth/me").status_code == 401
    assert platz.get("/api/messages").status_code == 401
    assert platz.post("/api/messages", json=NACHRICHT).status_code == 401
    # Anmeldungen über Codes (Startfenster, Melder, Beobachter) bleiben
    assert elw.get("/api/auth/me").status_code == 200
    assert melder.get("/api/auth/me").status_code == 200
    assert beobachter.get("/api/auth/me").status_code == 200
    assert sorted(a["name"] for a in elw.get("/api/auth/anmeldungen").json()) == ["Beobachter", "ELW", "Melder 1"]
    if neu != PASSWORT:
        assert login(platz, PASSWORT).status_code == 403
    assert login(platz, neu).status_code == 200
    assert platz.get("/api/auth/me").status_code == 200


def test_neues_passwort_schliesst_den_live_kanal(platz, elw, melder):
    with platz.websocket_connect("/api/ws/elw") as alt, elw.websocket_connect("/api/ws/elw") as starter:
        setze(NEUES)
        assert melder.post("/api/messages", json=NACHRICHT).status_code == 201
        assert starter.receive_json()["type"] == "nachricht.neu"
        with pytest.raises(WebSocketDisconnect):
            alt.receive_json()
    with pytest.raises(WebSocketDisconnect), platz.websocket_connect("/api/ws/elw"):
        pass


def test_ohne_passwortdatei_gilt_keine_passwort_anmeldung(platz, elw):
    (get_settings().data_dir / "elw-passwort.json").unlink()
    assert platz.get("/api/auth/me").status_code == 401
    assert elw.get("/api/auth/me").status_code == 200
    assert [a["name"] for a in elw.get("/api/auth/anmeldungen").json()] == ["ELW"]


def test_uploads_einer_beendeten_passwort_anmeldung_werden_aufgeraeumt(app, platz):
    bild = io.BytesIO()
    Image.new("RGB", (64, 48), "orange").save(bild, "JPEG")
    r = platz.post("/api/uploads/foto", files={"datei": ("f.jpg", bild.getvalue(), "image/jpeg")})
    assert r.status_code == 201, r.text

    def dateien() -> list:
        return [p for p in get_settings().vorlaeufig_dir.rglob("*") if p.is_file()]

    assert dateien()
    setze(NEUES)
    with TestClient(app) as c:  # die nächste Anmeldung räumt auf
        assert c.post("/api/auth/login", json=login_daten("M", "melder", "EA Brand")).status_code == 200
    assert dateien() == []


# --- 7: Kein ELW-Code im Browser ---


def test_zugang_liefert_dem_elw_nur_melder_und_beobachter(platz, elw):
    for client in (platz, elw):
        r = client.get("/api/zugang")
        assert r.status_code == 200
        assert [z["rolle"] for z in r.json()] == ["melder", "beobachter"]
        assert code("elw") not in r.text


@pytest.mark.parametrize("wer", ["elw", "melder", "beobachter"])
def test_kein_qr_bild_fuer_das_elw(request, monkeypatch, wer):
    client = request.getfixturevalue(wer)
    r = client.get("/api/zugang/elw/qr.svg")
    assert r.status_code == 403 and r.json() == {"detail": KEIN_QR}
    monkeypatch.delenv("MELDI_ADRESSE", raising=False)
    monkeypatch.setenv("MELDI_ADRESSE_FEHLT", "true")
    get_settings.cache_clear()
    r = client.get("/api/zugang/elw/qr.svg")  # vor der Prüfung der Adresse, also kein 409
    assert r.status_code == 403 and r.json() == {"detail": KEIN_QR}


def test_elw_code_ersetzen_beendet_das_startfenster_und_verraet_den_neuen_nicht(platz, elw):
    alt = code("elw")
    r = platz.post("/api/zugang/elw/ersetzen")
    assert r.status_code == 200
    assert [z["rolle"] for z in r.json()] == ["melder", "beobachter"]
    assert code("elw") != alt and code("elw") not in r.text
    assert elw.get("/api/auth/me").status_code == 401
    assert platz.get("/api/auth/me").status_code == 200


# --- 11: Update von Stand 0008 ---


def test_update_beendet_alte_elw_codes_und_ihre_anmeldungen(tmp_path, monkeypatch):
    monkeypatch.setenv("MELDI_DATA_DIR", str(tmp_path))
    get_settings.cache_clear()
    try:
        init_engine()
        command.upgrade(alembic_config(), "0008")
        # Anmeldung 3: als Melder mit dem ELW-Code angemeldet. Anmeldung 4: schon abgemeldet.
        anmeldungen = [
            (1, "elw", 1, None, "token-elw"),
            (2, "melder", 2, None, "token-melder"),
            (3, "melder", 1, None, "token-melder-mit-elw-code"),
            (4, "elw", 1, "2026-11-01 11:00:00", "token-abgemeldet"),
        ]
        with get_engine().begin() as conn:
            conn.execute(text(
                "INSERT INTO einsatz (id, bezeichnung, beginn, naechste_lfd_nr, uid) "
                f"VALUES (1, 'Alt', '2026-11-01 10:00:00', 1, '{'a' * 32}')"
            ))
            conn.execute(text("INSERT INTO user (id, name) VALUES (1, 'Erika')"))
            for zid, rolle in ((1, "elw"), (2, "melder"), (3, "beobachter")):
                conn.execute(text(
                    "INSERT INTO zugang (id, einsatz_id, rolle, code, erstellt_at) "
                    f"VALUES ({zid}, 1, '{rolle}', 'alter-{rolle}-code', '2026-11-01 10:00:00')"
                ))
            for aid, rolle, zid, abgemeldet, token in anmeldungen:
                conn.execute(
                    text(
                        "INSERT INTO anmeldung (id, user_id, einsatz_id, rolle, funktion, token_hash, angemeldet_at, "
                        "gueltig_bis, abgemeldet_at, zugang_id) VALUES (:id, 1, 1, :rolle, 'ELW', :hash, "
                        "'2026-11-01 10:00:00', '2099-01-01 00:00:00', :abgemeldet, :zugang)"
                    ),
                    {
                        "id": aid, "rolle": rolle, "hash": hashlib.sha256(token.encode()).hexdigest(),
                        "abgemeldet": abgemeldet, "zugang": zid,
                    },
                )

        with TestClient(create_app()) as c:
            def me(token: str) -> int:
                return c.get("/api/auth/me", headers={"Cookie": f"meldi_session={token}"}).status_code

            assert me("token-elw") == 401
            assert me("token-melder-mit-elw-code") == 401
            assert me("token-melder") == 200
            with new_session() as db:
                alt = db.get(Zugang, 1)
                assert alt.ersetzt_at is not None
                neu = db.query(Zugang).filter(Zugang.rolle == Rolle.ELW, Zugang.ersetzt_at.is_(None)).one()
                assert neu.code != "alter-elw-code" and len(neu.code) == 22
                for zid in (2, 3):
                    assert db.get(Zugang, zid).ersetzt_at is None
                assert {a.id for a in db.query(Anmeldung).filter(Anmeldung.abgemeldet_at.is_(None))} == {2}
                assert db.get(Anmeldung, 4).abgemeldet_at.hour == 11  # Beendete bleiben, wie sie sind
                neuer_code = neu.code
            anfrage = {"name": "N", "rolle": "elw", "funktion": "ELW"}
            assert c.post("/api/auth/login", json={**anfrage, "zugang": "alter-elw-code"}).status_code == 403
            assert c.post("/api/auth/login", json={**anfrage, "zugang": neuer_code}).status_code == 200
            melder = {"name": "M", "rolle": "melder", "funktion": "EA Brand", "zugang": "alter-melder-code"}
            assert c.post("/api/auth/login", json=melder).status_code == 200
    finally:
        get_settings.cache_clear()


# --- 12: Das Passwort bleibt nirgends liegen ---


def _keine_spur(inhalt: str | bytes) -> None:
    """Gesucht wird nach den reinen ASCII-Teilen, damit auch eine maskierte Schreibweise der Umlaute auffällt."""
    for teil in ("Geheim", "Vertraulich"):
        assert (teil.encode() if isinstance(inhalt, bytes) else teil) not in inhalt


def test_passwort_steht_weder_in_datenbank_noch_ablage(app, melder):
    setze()
    with TestClient(app) as c:
        assert login(c, FALSCH).status_code == 403
        assert login(c).status_code == 200
        assert c.post("/api/messages", json=NACHRICHT).status_code == 201
        dateien = [p for p in get_settings().data_dir.rglob("*") if p.is_file()]
        assert {"meldi.db", "nachricht.txt", "elw-passwort.json"} <= {p.name for p in dateien}
        for datei in dateien:
            _keine_spur(datei.read_bytes())
    inhalt = json.loads((get_settings().data_dir / "elw-passwort.json").read_text(encoding="utf-8"))
    assert set(inhalt) == {"salz", "hash", "stand"}
    assert len(inhalt["stand"]) == 32 and all(int(wert, 16) >= 0 for wert in inhalt.values())


def test_log_warnt_ohne_passwort_und_ohne_adresse(app, caplog):
    setze()
    bremse_mit_uhr(app)
    with TestClient(app, client=("192.168.8.51", 1)) as c:
        caplog.set_level(logging.DEBUG)
        caplog.clear()
        assert [login(c, FALSCH).status_code for _ in range(5)] == [403] * 5
        assert login(c).status_code == 429
    zeilen = [(z.levelname, z.getMessage()) for z in caplog.records]
    assert ("WARNING", "Falsches ELW-Passwort") in zeilen
    assert ("WARNING", "Zu viele Versuche mit dem ELW-Passwort, Absender gesperrt") in zeilen
    for _, meldung in zeilen:
        _keine_spur(meldung)
        assert "192.168.8.51" not in meldung


def test_log_einer_erfolgreichen_anmeldung_ohne_passwort(app, caplog):
    setze()
    caplog.set_level(logging.DEBUG)
    with TestClient(app) as c:
        assert login(c).status_code == 200
    for zeile in caplog.records:
        _keine_spur(zeile.getMessage())
