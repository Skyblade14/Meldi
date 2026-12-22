from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.config import get_settings
from app.db import new_session, utcnow
from app.main import create_app
from app.models import Anmeldung, Einsatz, Nachricht, Rolle, Status, User
from app.services import ablage, message_service
from tests.conftest import login_daten


def nachricht(**kw):
    return {"an": "Einsatzleitung", "inhalt": "Feuer unter Kontrolle", **kw}


def test_login_legt_person_an_und_rolle_kommt_aus_der_anmeldung(app):
    with TestClient(app) as c:
        r = c.post("/api/auth/login", json=login_daten(" Neue Person ", "melder", "EA Brand"))
        assert r.status_code == 200 and r.json()["name"] == "Neue Person"
        assert c.get("/api/auth/me").json()["rolle"] == "melder"
        r = c.post("/api/auth/login", json=login_daten("Neue Person", "elw", "ELW"))
        assert r.status_code == 200 and c.get("/api/auth/me").json()["rolle"] == "elw"


def test_login_funktion_nur_fuer_beobachter_optional(app):
    with TestClient(app) as c:
        assert c.post("/api/auth/login", json=login_daten("A", "melder")).status_code == 422
        r = c.post("/api/auth/login", json=login_daten("A", "beobachter"))
        assert r.status_code == 200 and r.json()["funktion"] == "Beobachter"


def test_login_ohne_namen_abgewiesen(app):
    with TestClient(app) as c:
        assert c.post("/api/auth/login", json=login_daten("   ", "beobachter")).status_code == 422


def test_login_beendet_bisherige_anmeldung(app, elw):
    with TestClient(app) as c:
        c.post("/api/auth/login", json=login_daten("Wechsel", "melder", "EA Brand"))
        c.post("/api/auth/login", json=login_daten("Wechsel", "elw", "ELW"))
    eintraege = [a for a in elw.get("/api/auth/anmeldungen").json() if a["name"] == "Wechsel"]
    assert [a["rolle"] for a in eintraege] == ["elw"]


def test_anmeldungen_nur_fuer_elw_und_ohne_abgemeldete(app, elw, melder, beobachter):
    assert melder.get("/api/auth/anmeldungen").status_code == 403
    assert beobachter.get("/api/auth/anmeldungen").status_code == 403
    assert {a["name"] for a in elw.get("/api/auth/anmeldungen").json()} == {"ELW", "Melder 1", "Beobachter"}
    melder.post("/api/auth/logout")
    assert {a["name"] for a in elw.get("/api/auth/anmeldungen").json()} == {"ELW", "Beobachter"}


def test_anmeldungen_ohne_abgelaufene_und_neueste_zuerst(elw, melder, beobachter):
    assert [a["name"] for a in elw.get("/api/auth/anmeldungen").json()] == ["Beobachter", "Melder 1", "ELW"]
    with new_session() as db:
        db.query(Anmeldung).filter(Anmeldung.funktion == "EA Brand").update(
            {Anmeldung.gueltig_bis: datetime.now(UTC) - timedelta(minutes=1)}
        )
        db.commit()
    assert [a["name"] for a in elw.get("/api/auth/anmeldungen").json()] == ["Beobachter", "ELW"]


def test_stt_fehler_ergibt_503(melder, stt):
    async def kaputt(audio, hint):
        raise RuntimeError("Modell fehlt")

    stt.transcribe = kaputt
    r = melder.post("/api/speech/transcribe", data={"field": "inhalt"}, files={"audio": ("a.webm", b"x")})
    assert r.status_code == 503


def test_me_und_logout(melder):
    with new_session() as db:
        einsatz_uid = db.scalars(select(Einsatz)).one().uid
    assert len(einsatz_uid) == 32
    assert melder.get("/api/auth/me").json() == {
        "name": "Melder 1", "rolle": "melder", "funktion": "EA Brand", "einsatz": "Test-Einsatz",
        "einsatz_uid": einsatz_uid,
    }
    assert melder.post("/api/auth/logout").status_code == 204
    assert melder.get("/api/auth/me").status_code == 401


def test_ohne_anmeldung_kein_zugriff(app):
    with TestClient(app) as c:
        assert c.get("/api/messages").status_code == 401
        assert c.post("/api/messages", json=nachricht()).status_code == 401
        assert c.post("/api/speech/transcribe", data={"field": "an"}, files={"audio": ("a.webm", b"x")}).status_code == 401


def test_nachricht_wer_an_wen_was_wann(melder):
    r = melder.post("/api/messages", json=nachricht(erfasst_at="2026-11-07T10:00:00+01:00"))
    assert r.status_code == 201
    n = r.json()
    assert n["lfd_nr"] == 1
    assert n["von_funktion"] == "EA Brand"
    assert n["von_name"] == "Melder 1"
    assert n["an"] == "Einsatzleitung"
    assert n["an_funktion_id"] is not None  # bekannte Funktion verknüpft
    assert "prioritaet" not in n
    assert n["status"] == "neu"
    assert n["erfasst_at"].startswith("2026-11-07T09:00:00")  # in UTC
    assert n["eingang_at"].endswith("Z") or "+00:00" in n["eingang_at"]


def test_handy_zeiten_ergeben_abweichung_und_nachgereicht(melder):
    jetzt = datetime.now(UTC)
    # Handy-Uhr geht 90 s nach, abgesendet vor 10 min (Handy-Uhr), jetzt erst übertragen
    handy = jetzt - timedelta(seconds=90)
    body = nachricht(abgesendet_at=(handy - timedelta(minutes=10)).isoformat(), uhr_handy=handy.isoformat())
    n = melder.post("/api/messages", json=body).json()
    assert 89 <= n["uhr_abweichung_s"] <= 92
    assert n["abgesendet_at"] is not None
    assert n["nachgereicht"] is True
    # Dieselben Werte stehen in der Liste und in der Datenbank
    assert melder.get("/api/messages").json()[0]["nachgereicht"] is True
    with new_session() as db:
        assert db.scalars(select(Nachricht)).one().uhr_abweichung_s == n["uhr_abweichung_s"]


def test_zeitversetzte_handy_uhr_gilt_nicht_als_nachgereicht(melder):
    jetzt = datetime.now(UTC)
    # Uhr geht 1 h vor: Absenden "vor 5 s" laut Handy, in Serverzeit ebenfalls vor 5 s
    handy = jetzt + timedelta(hours=1)
    n = melder.post("/api/messages", json=nachricht(
        abgesendet_at=(handy - timedelta(seconds=5)).isoformat(), uhr_handy=handy.isoformat()
    )).json()
    assert -3602 <= n["uhr_abweichung_s"] <= -3598
    assert n["nachgereicht"] is False


def test_ohne_handy_zeiten_nicht_nachgereicht(melder):
    n = melder.post("/api/messages", json=nachricht()).json()
    assert n["abgesendet_at"] is None and n["uhr_abweichung_s"] is None and n["nachgereicht"] is False
    # Ohne uhr_handy wird mit Abweichung 0 gerechnet
    alt = datetime.now(UTC) - timedelta(minutes=5)
    n = melder.post("/api/messages", json=nachricht(abgesendet_at=alt.isoformat())).json()
    assert n["uhr_abweichung_s"] is None and n["nachgereicht"] is True


def test_abgesendet_nach_uhr_handy_ergibt_422(melder):
    jetzt = datetime.now(UTC)
    r = melder.post("/api/messages", json=nachricht(
        abgesendet_at=jetzt.isoformat(), uhr_handy=(jetzt - timedelta(seconds=1)).isoformat()
    ))
    assert r.status_code == 422
    assert melder.get("/api/messages").json() == []


def test_gleiche_sende_id_ueber_neue_anmeldung_derselben_person(app, melder):
    body = nachricht(sende_id="sende-id-0001")
    erste = melder.post("/api/messages", json=body)
    with TestClient(app) as neu:  # Sitzung abgelaufen, Neuanmeldung mit demselben Namen
        assert neu.post("/api/auth/login", json=login_daten("Melder 1", "melder", "EA Brand")).status_code == 200
        zweite = neu.post("/api/messages", json=body)
    assert erste.status_code == 201 and zweite.status_code == 200
    assert zweite.json()["id"] == erste.json()["id"]
    with new_session() as db:
        assert len(db.scalars(select(Nachricht)).all()) == 1


def test_gleiche_sende_id_von_anderer_person_ist_eigene_nachricht(melder, melder2):
    body = nachricht(sende_id="sende-id-0001")
    erste = melder.post("/api/messages", json=body)
    zweite = melder2.post("/api/messages", json=body)
    assert erste.status_code == zweite.status_code == 201
    assert erste.json()["id"] != zweite.json()["id"]
    assert zweite.json()["von_name"] == "Melder 2"


def test_geprueft_false_landet_in_eingabe(melder):
    eingabe = {
        "inhalt": {"art": "sprache", "rohtext": "feuer", "modell": "m", "geprueft": False},
        "an": {"art": "text"},
    }
    n = melder.post("/api/messages", json=nachricht(eingabe=eingabe)).json()
    assert n["eingabe"]["inhalt"]["geprueft"] is False
    assert "geprueft" not in n["eingabe"]["an"]  # nicht gesetzt: kein Eintrag


def test_laufende_nummer_pro_einsatz(melder, melder2):
    nrs = [melder.post("/api/messages", json=nachricht()).json()["lfd_nr"] for _ in range(3)]
    nrs.append(melder2.post("/api/messages", json=nachricht()).json()["lfd_nr"])
    assert nrs == [1, 2, 3, 4]


def test_melder_sieht_nur_eigene(melder, melder2, elw):
    melder.post("/api/messages", json=nachricht(inhalt="von 1"))
    melder2.post("/api/messages", json=nachricht(inhalt="von 2"))
    assert [n["inhalt"] for n in melder.get("/api/messages").json()] == ["von 1"]
    assert [n["inhalt"] for n in elw.get("/api/messages").json()] == ["von 2", "von 1"]


def test_elw_endpunkte_nur_fuer_elw(melder, elw):
    nid = melder.post("/api/messages", json=nachricht()).json()["id"]
    assert melder.get(f"/api/messages/{nid}").status_code == 403
    assert melder.get(f"/api/messages/{nid}/audit").status_code == 403
    assert elw.get(f"/api/messages/{nid}").status_code == 200


def test_audit_bei_erstellung(melder, elw):
    nid = melder.post("/api/messages", json=nachricht()).json()["id"]
    audit = elw.get(f"/api/messages/{nid}/audit").json()
    assert len(audit) == 1
    assert audit[0]["aktion"] == "erstellt"
    assert audit[0]["funktion"] == "EA Brand"
    assert audit[0]["aenderungen"]["inhalt"] == {"alt": None, "neu": "Feuer unter Kontrolle"}


def test_eingabeart_wird_gespeichert(melder):
    eingabe = {"an": {"art": "text"}, "inhalt": {"art": "sprache", "rohtext": "feuer unter kontrolle", "modell": "large-v3-turbo"}}
    n = melder.post("/api/messages", json=nachricht(eingabe=eingabe)).json()
    assert n["eingabe"]["inhalt"] == {"art": "sprache", "rohtext": "feuer unter kontrolle", "modell": "large-v3-turbo"}


def test_validierung(melder):
    assert melder.post("/api/messages", json=nachricht(inhalt="")).status_code == 422
    assert melder.post("/api/messages", json=nachricht(erfasst_at="2026-11-07T10:00:00")).status_code == 422


def test_elw_bekommt_neue_nachricht_live(melder, elw):
    with elw.websocket_connect("/api/ws/elw") as ws:
        melder.post("/api/messages", json=nachricht(inhalt="Live!"))
        event = ws.receive_json()
    assert event["type"] == "nachricht.neu"
    assert event["nachricht"]["inhalt"] == "Live!"


def test_websocket_nicht_fuer_melder(melder):
    import pytest
    from starlette.websockets import WebSocketDisconnect

    with pytest.raises(WebSocketDisconnect), melder.websocket_connect("/api/ws/elw") as ws:
        ws.receive_json()


def test_transcribe_empfaenger_mit_vorschlaegen(melder, stt):
    stt.next_text = "Einsatzabschnitt Wasser"
    r = melder.post("/api/speech/transcribe", data={"field": "an"}, files={"audio": ("a.webm", b"audio", "audio/webm")})
    assert r.status_code == 200
    body = r.json()
    assert body["text"] == "Einsatzabschnitt Wasser"
    assert body["vorschlaege"][0]["name"] == "EA Wasserversorgung"
    # Funktionen des Einsatzes landen als Vokabular im Prompt
    hint = stt.calls[0][1]
    assert hint.field == "an" and "EA Brand" in hint.prompt


def test_transcribe_inhalt_ohne_vorschlaege(melder, stt):
    stt.next_text = "Feuer aus."
    r = melder.post("/api/speech/transcribe", data={"field": "inhalt"}, files={"audio": ("a.m4a", b"audio", "audio/mp4")})
    assert r.json()["vorschlaege"] == []
    assert "Atemschutz" in stt.calls[0][1].prompt


def test_transcribe_ungueltiges_feld(melder):
    r = melder.post("/api/speech/transcribe", data={"field": "xyz"}, files={"audio": ("a.webm", b"audio")})
    assert r.status_code == 422


def test_keine_caching_header_fuer_api(melder):
    r = melder.get("/api/auth/me")
    assert r.headers["cache-control"] == "no-store"
    assert "default-src 'self'" in r.headers["content-security-policy"]


def test_session_cookie_flags(app):
    with TestClient(app) as c:
        r = c.post("/api/auth/login", json=login_daten("Melder 1", "melder", "EA Brand"))
        cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie


def test_alte_clients_mit_prioritaet_werden_nicht_abgewiesen(melder):
    r = melder.post("/api/messages", json=nachricht(prioritaet="blitz"))
    assert r.status_code == 201 and "prioritaet" not in r.json()


# --- Status und Beobachter (Phase 4) ---


def test_status_setzen_mit_audit_und_live(melder, elw, beobachter):
    nid = melder.post("/api/messages", json=nachricht()).json()["id"]
    with beobachter.websocket_connect("/api/ws/elw") as ws:
        r = elw.put(f"/api/messages/{nid}/status", json={"status": "erledigt"})
        event = ws.receive_json()
    assert r.status_code == 200 and r.json()["status"] == "erledigt"
    assert event["type"] == "nachricht.geaendert"
    assert event["nachricht"]["id"] == nid and event["nachricht"]["status"] == "erledigt"

    audit = elw.get(f"/api/messages/{nid}/audit").json()
    assert [(a["aktion"], a["funktion"], a["name"]) for a in audit] == [
        ("erstellt", "EA Brand", "Melder 1"),
        ("status", "ELW", "ELW"),
    ]
    assert audit[1]["aenderungen"] == {"status": {"alt": "neu", "neu": "erledigt"}}


def test_audit_kennt_den_stand_beim_schreiben(melder, elw):
    """Zwei ELW-Plätze gleichzeitig: Platz 1 hat die Nachricht noch als „neu“ gelesen, Platz 2 ist schneller und setzt „erledigt“, Platz 1 danach wieder „neu“."""
    nid = melder.post("/api/messages", json=nachricht()).json()["id"]
    with new_session() as platz1, new_session() as platz2:
        veraltet = platz1.get(Nachricht, nid)
        anmeldung1 = platz1.scalars(select(Anmeldung).where(Anmeldung.funktion == "ELW")).one()
        anmeldung2 = platz2.scalars(select(Anmeldung).where(Anmeldung.funktion == "ELW")).one()
        message_service.setze_status(platz2, anmeldung2, platz2.get(Nachricht, nid), Status.ERLEDIGT)
        message_service.setze_status(platz1, anmeldung1, veraltet, Status.NEU)
    status = [a["aenderungen"]["status"] for a in elw.get(f"/api/messages/{nid}/audit").json()[1:]]
    assert status == [{"alt": "neu", "neu": "erledigt"}, {"alt": "erledigt", "neu": "neu"}]


def test_gleicher_status_ohne_audit(melder, elw):
    nid = melder.post("/api/messages", json=nachricht()).json()["id"]
    assert elw.put(f"/api/messages/{nid}/status", json={"status": "neu"}).status_code == 200
    assert len(elw.get(f"/api/messages/{nid}/audit").json()) == 1


def test_status_validierung_und_rechte(melder, elw, beobachter):
    nid = melder.post("/api/messages", json=nachricht()).json()["id"]
    assert elw.put(f"/api/messages/{nid}/status", json={"status": "weitergeleitet"}).status_code == 422
    assert elw.put(f"/api/messages/{nid}/status", json={"status": "gesichtet"}).status_code == 422  # entfallen
    assert melder.put(f"/api/messages/{nid}/status", json={"status": "erledigt"}).status_code == 403
    assert beobachter.put(f"/api/messages/{nid}/status", json={"status": "erledigt"}).status_code == 403
    assert elw.put("/api/messages/999/status", json={"status": "erledigt"}).status_code == 404
    assert elw.get(f"/api/messages/{nid}").json()["status"] == "neu"


def test_beobachter_liest_alles_und_erfasst_nichts(melder, melder2, beobachter):
    nid = melder.post("/api/messages", json=nachricht(inhalt="von 1")).json()["id"]
    melder2.post("/api/messages", json=nachricht(inhalt="von 2"))
    assert beobachter.get("/api/auth/me").json()["rolle"] == "beobachter"
    assert [n["inhalt"] for n in beobachter.get("/api/messages").json()] == ["von 2", "von 1"]
    assert beobachter.get(f"/api/messages/{nid}").status_code == 200
    assert beobachter.get(f"/api/messages/{nid}/audit").status_code == 200
    assert beobachter.post("/api/messages", json=nachricht()).status_code == 403
    r = beobachter.post("/api/speech/transcribe", data={"field": "inhalt"}, files={"audio": ("a.webm", b"x")})
    assert r.status_code == 403


def test_elw_erfasst_selbst(elw):
    r = elw.post("/api/messages", json=nachricht(an="EA Brand", inhalt="Per Funk: Lage stabil"))
    assert r.status_code == 201 and r.json()["von_funktion"] == "ELW"


def test_beobachter_laedt_keine_fotos_hoch(beobachter):
    r = beobachter.post("/api/uploads/foto", files={"datei": ("f.jpg", b"x", "image/jpeg")})
    assert r.status_code == 403


def test_elw_sieht_in_der_melder_ansicht_nur_eigene(melder, elw):
    melder.post("/api/messages", json=nachricht(inhalt="vom Melder"))
    elw.post("/api/messages", json=nachricht(inhalt="vom ELW"))
    assert [n["inhalt"] for n in elw.get("/api/messages", params={"nur_eigene": True}).json()] == ["vom ELW"]
    assert len(elw.get("/api/messages").json()) == 2


# --- Einsatz öffnen (Phase 5) ---


def test_health_ohne_anmeldung(app):
    with TestClient(app) as c:
        assert c.get("/api/health").json() == {"ok": True, "stt_bereit": True, "stt_fehler": False, "stt_modell": "fake"}


def test_technik_fuer_elw_vollstaendig_mit_bereiter_spracherkennung(viel_platz, elw):
    r = elw.get("/api/technik")
    assert r.status_code == 200
    d = r.json()
    assert set(d) == {
        "stand", "stufe", "meldungen", "spracherkennung", "ablage", "lokal", "verbindungen", "version", "laeuft_seit",
    }
    assert d["stufe"] == "ok" and d["meldungen"] == []
    assert d["spracherkennung"] == {
        "aktiv": True, "bereit": True, "ladefehler": False, "modell": "fake", "warteschlange": 0,
        "antwortzeit_s": None, "anzahl_gemessen": 0,
    }
    assert set(d["ablage"]) == {
        "pfad", "beschreibbar", "haengt_seit_s", "frei_bytes", "gesamt_bytes", "letzter_fehler_at", "letzter_erfolg_at",
    }
    assert d["ablage"]["pfad"] == str(get_settings().ablage_root) and d["ablage"]["beschreibbar"] is True
    assert d["ablage"]["haengt_seit_s"] is None and d["ablage"]["frei_bytes"] > 0
    assert set(d["lokal"]) == {"pfad", "frei_bytes", "gesamt_bytes", "datenbank_bytes"}
    assert d["lokal"]["datenbank_bytes"] > 0 and d["lokal"]["frei_bytes"] > 0
    assert d["verbindungen"] == 0 and d["laeuft_seit"] <= d["stand"]


def test_technik_ohne_spracherkennung_ist_rot(db_url):
    app = create_app(migrate=False)  # MELDI_STT_ENABLED=false: kein Modell
    with TestClient(app) as c:
        assert c.post("/api/auth/login", json=login_daten("ELW", "elw", "ELW")).status_code == 200
        d = c.get("/api/technik").json()
    assert d["stufe"] == "fehler"
    assert d["spracherkennung"]["aktiv"] is False and d["spracherkennung"]["bereit"] is False
    assert d["spracherkennung"]["modell"] is None
    assert [(m["bereich"], m["stufe"]) for m in d["meldungen"]] == [("spracherkennung", "fehler")]


def test_speech_status_gibt_es_nicht_mehr(melder):
    assert melder.get("/api/speech/status").status_code in (404, 405)


def test_einsatz_oeffnen_legt_nur_einmal_an(tmp_path, monkeypatch):
    monkeypatch.setenv("MELDI_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("MELDI_EINSATZ_KENNUNG", "abc123")
    monkeypatch.setenv("MELDI_EINSATZ_BEZEICHNUNG", "B3 Hauptstraße")
    monkeypatch.setenv("MELDI_ABLAGE_DIR", str(tmp_path / "nas"))
    get_settings.cache_clear()
    try:
        for _ in range(2):  # zweiter Start: derselbe Einsatz wird fortgesetzt
            with TestClient(create_app()) as c:
                r = c.post("/api/auth/login", json=login_daten("A", "elw", "ELW"))
                assert r.json()["einsatz"] == "B3 Hauptstraße"
        assert (tmp_path / "einsaetze" / "abc123" / "meldi.db").is_file()
        assert not (tmp_path / "nas" / "meldi.db").exists()
        with new_session() as db:
            assert db.query(Einsatz).count() == 1
    finally:
        get_settings.cache_clear()


def test_service_worker_wird_ohne_cache_und_als_javascript_ausgeliefert(db_url, stt, tmp_path, monkeypatch):
    dist = tmp_path / "dist"
    (dist / "melder").mkdir(parents=True)
    (dist / "melder" / "sw.js").write_text("self.addEventListener('fetch', () => {});", encoding="utf-8")
    (dist / "melder" / "index.html").write_text("<html></html>", encoding="utf-8")
    monkeypatch.setenv("MELDI_FRONTEND_DIST", str(dist))
    get_settings.cache_clear()
    with TestClient(create_app(stt=stt, migrate=False)) as c:
        r = c.get("/melder/sw.js")
        assert r.status_code == 200
        assert r.headers["content-type"].split(";")[0] in {"text/javascript", "application/javascript"}
        assert r.headers["cache-control"] == "no-cache"
        assert "service-worker-allowed" not in r.headers  # Gültigkeitsbereich /melder/ ergibt sich aus dem Pfad
        assert "cache-control" not in c.get("/melder/").headers


# --- Proxy-Header: Meldi hinter einem Reverse Proxy ---


def _wie_im_betrieb(app, absender: str, proxy=None) -> TestClient:
    """Die App so verpackt, wie uvicorn sie mit dem Server-Kommando des Startfensters ausliefert, mit der Adresse des
    Absenders. So prüft der Test das echte Verhalten und nicht eine nachgebaute Middleware."""
    import uvicorn

    from app.starter import prozesse

    kommando = prozesse.server_kommando(proxy)
    erlaubt = kommando[kommando.index("--forwarded-allow-ips") + 1]
    konfig = uvicorn.Config(app, forwarded_allow_ips=erlaubt, log_config=None)
    konfig.load()
    return TestClient(konfig.loaded_app, client=(absender, 50000))


def _elw_links(client: TestClient, **kopfzeilen) -> list[str]:
    assert client.post("/api/auth/login", json=login_daten("ELW", "elw", "ELW")).status_code == 200
    r = client.get("/api/zugang", headers=kopfzeilen)
    assert r.status_code == 200
    return [z["link"] for z in r.json()]


def test_proxy_von_loopback_setzt_die_links_auf_https(app):
    with _wie_im_betrieb(app, "127.0.0.1") as c:
        links = _elw_links(c, **{"X-Forwarded-Proto": "https", "X-Forwarded-For": "192.168.8.50"})
        assert links and all(link.startswith("https://testserver/") for link in links)


def test_proxy_header_von_fremder_adresse_bewirken_nichts(app):
    with _wie_im_betrieb(app, "192.168.8.50") as c:
        links = _elw_links(c, **{"X-Forwarded-Proto": "https", "X-Forwarded-For": "127.0.0.1"})
        assert links and all(link.startswith("http://testserver/") for link in links)


def test_ohne_proxy_header_bleibt_es_bei_http(app):
    with _wie_im_betrieb(app, "127.0.0.1") as c:
        assert all(link.startswith("http://testserver/") for link in _elw_links(c))


def test_proxy_in_einem_konfigurierten_netz_wird_geglaubt_auch_mit_host_bits(app, tmp_path):
    """„192.168.8.2/24“ liest uvicorn streng nicht. Meldi gibt das Netz deshalb normalisiert weiter, sonst glaubte es
    keinem Proxy mehr und die Links blieben still bei http://."""
    import json

    from app.starter import proxy as proxy_modul

    (tmp_path / "einstellungen.json").write_text(json.dumps({"proxy_adressen": ["192.168.8.2/24"]}), encoding="utf-8")
    eigener = proxy_modul.lade(tmp_path)
    kopf = {"X-Forwarded-Proto": "https"}
    with _wie_im_betrieb(app, "192.168.8.77", eigener) as c:  # im Netz des Proxys
        assert all(link.startswith("https://") for link in _elw_links(c, **kopf))
    with _wie_im_betrieb(app, "10.0.0.5", eigener) as c:  # außerhalb
        assert all(link.startswith("http://") for link in _elw_links(c, **kopf))
    with _wie_im_betrieb(app, "127.0.0.1", eigener) as c:  # Loopback gilt nur, wenn es in der Liste steht
        assert all(link.startswith("http://") for link in _elw_links(c, **kopf))


# --- Steuerzeichen und leere Felder ---

UMBRUECHE = ["\n", "\r\n", "\u2028", "\x85"]
UMBRUCH_NAMEN = ["lf", "crlf", "u2028", "x85"]


@pytest.mark.parametrize("umbruch", UMBRUECHE, ids=UMBRUCH_NAMEN)
def test_umbruch_im_empfaenger_wird_als_leerzeichen_gespeichert(melder, umbruch):
    zusatz = "Eingang ELW:      01.01.2020 00:00:00"
    r = melder.post("/api/messages", json=nachricht(an=f"ELW{umbruch}{zusatz}"))
    assert r.status_code == 201
    assert r.json()["an"] == f"ELW {zusatz}"
    assert melder.get("/api/messages").json()[0]["an"] == f"ELW {zusatz}"
    with new_session() as db:
        assert db.scalars(select(Nachricht)).one().an == f"ELW {zusatz}"


@pytest.mark.parametrize("umbruch", UMBRUECHE, ids=UMBRUCH_NAMEN)
def test_umbruch_in_name_und_funktion_wird_bei_der_anmeldung_einzeilig(app, umbruch):
    with TestClient(app) as c:
        r = c.post("/api/auth/login", json=login_daten(f"Neue{umbruch}Person", "melder", f"EA{umbruch}Brand"))
        assert r.status_code == 200
        me = c.get("/api/auth/me").json()
    assert me["name"] == "Neue Person" and me["funktion"] == "EA Brand"


@pytest.mark.parametrize(("name", "funktion"), [("\x01\x7f", "EA Brand"), ("A", "\x01\x7f")], ids=["name", "funktion"])
def test_name_oder_funktion_nur_aus_steuerzeichen_ergibt_422(app, name, funktion):
    with TestClient(app) as c:
        assert c.post("/api/auth/login", json=login_daten(name, "melder", funktion)).status_code == 422
        assert c.get("/api/auth/me").status_code == 401


@pytest.mark.parametrize(
    "felder",
    [{"an": "   "}, {"inhalt": " \n "}, {"an": "\t"}, {"an": "\x01\x7f"}, {"inhalt": "\u2028"}],
    ids=["an-leerzeichen", "inhalt-leerzeilen", "an-tabulator", "an-steuerzeichen", "inhalt-u2028"],
)
def test_leeres_feld_ergibt_422_und_verbraucht_keine_nummer(melder, felder):
    assert melder.post("/api/messages", json=nachricht(**felder)).status_code == 422
    assert melder.get("/api/messages").json() == []
    r = melder.post("/api/messages", json=nachricht())
    assert r.status_code == 201 and r.json()["lfd_nr"] == 1


@pytest.mark.parametrize("an", [" ELW ", "ELW\n", "\x01ELW\x7f"], ids=["leerzeichen", "umbruch", "steuerzeichen"])
def test_raender_von_empfaenger_und_inhalt_werden_entfernt(melder, an):
    n = melder.post("/api/messages", json=nachricht(an=an, inhalt=" \n Lage stabil \n ")).json()
    assert n["an"] == "ELW" and n["inhalt"] == "Lage stabil"
    assert n["an_funktion_id"] is not None  # die bekannte Funktion bleibt verknüpft
    with new_session() as db:
        gespeichert = db.scalars(select(Nachricht)).one()
        assert (gespeichert.an, gespeichert.inhalt) == ("ELW", "Lage stabil")


@pytest.mark.parametrize(("feld", "grenze"), [("an", 120), ("inhalt", 5000)])
def test_laengengrenze_gilt_nach_dem_entfernen_der_raender(melder, feld, grenze):
    assert melder.post("/api/messages", json=nachricht(**{feld: "a" * (grenze + 1)})).status_code == 422
    r = melder.post("/api/messages", json=nachricht(**{feld: f" {'a' * grenze} "}))
    assert r.status_code == 201 and r.json()[feld] == "a" * grenze


def test_tabulator_im_empfaenger_bleibt_erhalten(melder):
    r = melder.post("/api/messages", json=nachricht(an="EA\tBrand"))
    assert r.status_code == 201 and r.json()["an"] == "EA\tBrand"
    with new_session() as db:
        assert db.scalars(select(Nachricht)).one().an == "EA\tBrand"


@pytest.mark.parametrize("stelle", ["vorlaeufige_anmeldungen", "verwerfen"])
def test_ein_fehler_beim_aufraeumen_verhindert_die_anmeldung_nicht(app, melder, monkeypatch, stelle):
    with new_session() as db:
        for a in db.query(Anmeldung).all():
            a.gueltig_bis = utcnow() - timedelta(minutes=1)
        db.commit()
    melder_ordner = get_settings().vorlaeufig_dir / "1"
    melder_ordner.mkdir(parents=True)

    aufrufe = []

    def kaputt(*_a, **_kw):
        aufrufe.append(1)
        raise OSError("Laufwerk weg")

    monkeypatch.setattr(ablage, stelle, kaputt)
    neu = TestClient(app)  # ohne `with`: Das wäre ein Serverstart, und der räumt `vorlaeufig/` leer
    r = neu.post("/api/auth/login", json=login_daten("Neu", "melder", "EA Brand"))
    assert r.status_code == 200, r.text
    assert aufrufe


def test_aufraeumen_trifft_keine_anmeldung_die_gleichzeitig_entsteht(app, monkeypatch):
    """Erst die Ordner auflisten, dann die gültigen Anmeldungen abfragen, sonst gehen frische Uploads verloren."""
    auflisten = ablage.vorlaeufige_anmeldungen
    frisch: list[int] = []

    def dazwischen() -> list[int]:
        with new_session() as db:  # jemand meldet sich genau jetzt an und lädt schon hoch
            vorhandene = db.scalars(select(Einsatz)).one()
            a = Anmeldung(
                user=User(name="Dazwischen"), einsatz_id=vorhandene.id, rolle=Rolle.MELDER, funktion="EA Brand",
                token_hash="x" * 64, angemeldet_at=utcnow(), gueltig_bis=utcnow() + timedelta(hours=1),
            )
            db.add(a)
            db.commit()
            frisch.append(a.id)
        ablage.vormerken(frisch[0], art="audio", feld="inhalt", ext="webm", data=b"ton", meta={})
        return auflisten()

    monkeypatch.setattr(ablage, "vorlaeufige_anmeldungen", dazwischen)
    r = TestClient(app).post("/api/auth/login", json=login_daten("Neu", "melder", "EA Brand"))
    assert r.status_code == 200, r.text
    assert len(list((get_settings().vorlaeufig_dir / str(frisch[0])).iterdir())) == 2
