import hashlib
import io
import json
import os
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import select

from app.config import get_settings
from app.db import new_session
from app.models import Einsatz, Nachricht
from app.services import ablage, message_service
from tests.conftest import login_daten


def nachricht(**kw):
    return {"an": "Einsatzleitung", "inhalt": "Feuer unter Kontrolle", **kw}


def sprich(
    client, stt, text: str, feld: str = "inhalt", audio: bytes = b"audio", sende_id: str | None = None
) -> str | None:
    stt.next_text = text
    daten = {"field": feld, **({"sende_id": sende_id} if sende_id else {})}
    r = client.post("/api/speech/transcribe", data=daten, files={"audio": ("a.webm", audio, "audio/webm")})
    assert r.status_code == 200, r.text
    return r.json()["aufnahme_id"]


def einsatz_ordner():
    (ordner,) = [p for p in get_settings().ablage_root.iterdir() if p.name != ablage.SENDEN]
    return ordner


def vorlaeufig(anmeldung_id: int = 1):
    d = get_settings().vorlaeufig_dir / str(anmeldung_id)
    return sorted(p.name for p in d.iterdir()) if d.is_dir() else []


def test_nachricht_landet_menschenlesbar_in_der_ablage(melder):
    eingabe = {"inhalt": {"art": "sprache", "rohtext": "feuer", "modell": "m"}}
    melder.post("/api/messages", json=nachricht(eingabe=eingabe))
    ordner = einsatz_ordner()
    assert ordner.name.endswith("_Test-Einsatz_E1")
    assert json.loads((ordner / "einsatz.json").read_text(encoding="utf-8"))["bezeichnung"] == "Test-Einsatz"

    n_ordner = ordner / "0001_EA-Brand"
    txt = (n_ordner / "nachricht.txt").read_text(encoding="utf-8")
    assert "Nachricht Nr. 1" in txt and "EA Brand (Melder 1)" in txt and "Feuer unter Kontrolle" in txt
    assert "Inhalt: feuer" in txt  # Rohtext der Erkennung
    daten = json.loads((n_ordner / "nachricht.json").read_text(encoding="utf-8"))
    assert daten["an"] == "Einsatzleitung" and daten["anhaenge"] == []
    (zeile,) = (n_ordner / "protokoll.jsonl").read_text(encoding="utf-8").splitlines()
    assert json.loads(zeile)["aktion"] == "erstellt"


def test_nachgereicht_und_nicht_geprueft_stehen_in_der_ablage(melder, monkeypatch):
    jetzt = datetime.now(UTC)
    # Serverzeit festhalten: Sonst rechnet ein langsamer Runner bis zum Eingang schon 31 s Abweichung.
    monkeypatch.setattr(message_service, "utcnow", lambda: jetzt)
    handy = jetzt - timedelta(seconds=30)
    eingabe = {"inhalt": {"art": "sprache", "rohtext": "feuer", "modell": "m", "geprueft": False}}
    melder.post("/api/messages", json=nachricht(
        eingabe=eingabe, abgesendet_at=(handy - timedelta(minutes=20)).isoformat(), uhr_handy=handy.isoformat()
    ))
    n_ordner = einsatz_ordner() / "0001_EA-Brand"
    txt = (n_ordner / "nachricht.txt").read_text(encoding="utf-8")
    assert "Abgesendet Handy: " in txt
    assert "Handy-Uhr geht 30 s nach" in txt
    assert "nachgereicht" in txt
    assert "Text vom Melder nicht geprüft (Inhalt)" in txt
    daten = json.loads((n_ordner / "nachricht.json").read_text(encoding="utf-8"))
    assert daten["nachgereicht"] is True and daten["uhr_abweichung_s"] == 30
    assert daten["abgesendet_at"].startswith(f"{(handy - timedelta(minutes=20)):%Y-%m-%dT%H:%M}")
    assert daten["nicht_geprueft"] == ["inhalt"]


def test_ablage_ohne_handy_zeiten_bleibt_unveraendert(melder):
    melder.post("/api/messages", json=nachricht())
    n_ordner = einsatz_ordner() / "0001_EA-Brand"
    txt = (n_ordner / "nachricht.txt").read_text(encoding="utf-8")
    assert "Abgesendet" not in txt and "Hinweis" not in txt and "Uhr-Abweichung" not in txt
    daten = json.loads((n_ordner / "nachricht.json").read_text(encoding="utf-8"))
    assert not {"abgesendet_at", "uhr_abweichung_s", "nachgereicht", "nicht_geprueft"} & daten.keys()


def test_aufnahmen_werden_mit_pruefsumme_uebernommen(melder, elw, stt):
    an = sprich(melder, stt, "Einsatzleitung", feld="an", audio=b"an-audio")
    i1 = sprich(melder, stt, "Feuer", audio=b"inhalt-1")
    i2 = sprich(melder, stt, "unter Kontrolle", audio=b"inhalt-2")
    n = melder.post("/api/messages", json=nachricht(anhaenge=[an, i1, i2])).json()

    assert [(a["dateiname"], a["feld"]) for a in n["anhaenge"]] == [
        ("an_1.webm", "an"), ("inhalt_1.webm", "inhalt"), ("inhalt_2.webm", "inhalt"),
    ]
    assert n["anhaenge"][1]["meta"]["rohtext"] == "Feuer"
    n_ordner = einsatz_ordner() / "0001_EA-Brand"
    assert (n_ordner / "inhalt_2.webm").read_bytes() == b"inhalt-2"
    daten = json.loads((n_ordner / "nachricht.json").read_text(encoding="utf-8"))
    assert daten["anhaenge"][0]["sha256"] == hashlib.sha256(b"an-audio").hexdigest()
    assert "inhalt_2.webm" in (n_ordner / "nachricht.txt").read_text(encoding="utf-8")

    audit = elw.get(f"/api/messages/{n['id']}/audit").json()
    assert audit[0]["aenderungen"]["anhaenge"]["neu"][0]["datei"] == "an_1.webm"

    url = f"/api/messages/{n['id']}/anhaenge/{n['anhaenge'][0]['id']}"
    r = elw.get(url)
    assert r.status_code == 200 and r.content == b"an-audio"
    assert r.headers["content-type"] == "audio/webm" and r.headers["cache-control"] == "no-store"
    assert melder.get(url).status_code == 403


def test_nicht_gesendete_aufnahmen_werden_geloescht(melder, stt):
    sprich(melder, stt, "Einsatzleitung", feld="an")  # verworfen, neu eingesprochen
    an = sprich(melder, stt, "Einsatzleitung", feld="an")
    assert len(vorlaeufig()) == 4  # je Aufnahme Datei + JSON
    melder.post("/api/messages", json=nachricht(anhaenge=[an]))
    assert vorlaeufig() == []
    assert sorted(p.name for p in (einsatz_ordner() / "0001_EA-Brand").glob("*.webm")) == ["an_1.webm"]


def test_abmelden_loescht_vorlaeufige_aufnahmen(melder, stt):
    sprich(melder, stt, "Feuer")
    assert vorlaeufig()
    melder.post("/api/auth/logout")
    assert vorlaeufig() == []


def test_leere_erkennung_wird_nicht_abgelegt(melder, stt):
    assert sprich(melder, stt, "") is None
    assert vorlaeufig() == []


def test_fremde_oder_fehlende_anhaenge_blockieren_nicht(melder, melder2, elw, stt):
    fremd = sprich(melder2, stt, "Feuer")
    eigen = sprich(melder, stt, "Feuer")
    r = melder.post("/api/messages", json=nachricht(anhaenge=[fremd, "0" * 32, "../../etwas", eigen]))
    assert r.status_code == 201
    n = r.json()
    assert n["fehlende_anhaenge"] == 3
    assert [a["dateiname"] for a in n["anhaenge"]] == ["inhalt_1.webm"]  # nichts Fremdes übernommen
    assert vorlaeufig(2)  # die Aufnahme von Melder 2 bleibt unangetastet
    audit = elw.get(f"/api/messages/{n['id']}/audit").json()
    assert audit[0]["aenderungen"]["fehlende_anhaenge"]["neu"] == 3
    txt = (einsatz_ordner() / "0001_EA-Brand" / "nachricht.txt").read_text(encoding="utf-8")
    assert "3 Anhang/Anhänge kamen nicht an" in txt


def test_nach_serverneustart_kommt_die_nachricht_trotzdem_an(app, melder, stt):
    aufnahme = sprich(melder, stt, "Feuer")
    with TestClient(app):  # Neustart räumt vorläufige Uploads ab
        pass
    r = melder.post("/api/messages", json=nachricht(anhaenge=[aufnahme]))
    assert r.status_code == 201 and r.json()["fehlende_anhaenge"] == 1


def test_wiederholtes_absenden_legt_keine_zweite_nachricht_an(melder, elw, stt):
    aufnahme = sprich(melder, stt, "Feuer")
    body = nachricht(anhaenge=[aufnahme], sende_id="a1b2c3d4e5f6a7b8")
    with elw.websocket_connect("/api/ws/elw") as ws:
        erste = melder.post("/api/messages", json=body)
        assert ws.receive_json()["nachricht"]["lfd_nr"] == 1
        # Antwort ging verloren, das Handy sendet erneut – die Aufnahme ist inzwischen übernommen.
        zweite = melder.post("/api/messages", json=body)
    assert erste.status_code == 201 and zweite.status_code == 200
    assert zweite.json()["id"] == erste.json()["id"]
    assert zweite.json()["anhaenge"][0]["dateiname"] == "inhalt_1.webm"
    assert len(elw.get("/api/messages").json()) == 1
    # Eine neue Sende-ID ist eine neue Nachricht
    assert melder.post("/api/messages", json=nachricht(sende_id="neueid123")).json()["lfd_nr"] == 2


def test_mime_typ_kommt_nie_vom_handy(melder, elw, stt):
    stt.next_text = "Feuer"
    r = melder.post("/api/speech/transcribe", data={"field": "inhalt"},
                    files={"audio": ("a.html", b"<html>", "text/html")})
    n = melder.post("/api/messages", json=nachricht(anhaenge=[r.json()["aufnahme_id"]])).json()
    (a,) = n["anhaenge"]
    assert a["dateiname"] == "inhalt_1.bin" and a["mime"] == "application/octet-stream"
    antwort = elw.get(f"/api/messages/{n['id']}/anhaenge/{a['id']}")
    assert antwort.headers["content-type"] == "application/octet-stream"
    assert antwort.headers["content-disposition"].startswith("attachment")


def test_rest_eines_abgebrochenen_absendens_wird_beiseitegeschoben(melder):
    melder.post("/api/messages", json=nachricht())
    rest = einsatz_ordner() / "0002_EA-Brand"
    rest.mkdir()
    (rest / "foto_1.jpg").write_bytes(b"rest")
    assert melder.post("/api/messages", json=nachricht()).status_code == 201
    assert (rest / "nachricht.txt").is_file()
    (alt,) = einsatz_ordner().glob("0002_EA-Brand_alt_*")
    assert (alt / "foto_1.jpg").read_bytes() == b"rest"


def test_ablageordner_bleibt_fest(melder, elw, stt, db_url):
    from app.db import new_session
    from app.models import Einsatz

    erste = melder.post("/api/messages", json=nachricht(anhaenge=[sprich(melder, stt, "Feuer")])).json()
    with new_session() as db:
        db.get(Einsatz, 1).bezeichnung = "Umbenannt"
        db.commit()
    melder.post("/api/messages", json=nachricht())
    assert einsatz_ordner().name.endswith("_Test-Einsatz_E1")  # weiterhin genau ein Einsatzordner
    assert elw.get(f"/api/messages/{erste['id']}/anhaenge/{erste['anhaenge'][0]['id']}").status_code == 200


def test_fehler_beim_ablegen_hinterlaesst_nichts(app, stt, monkeypatch):
    with TestClient(app, raise_server_exceptions=False) as melder:
        melder.post("/api/auth/login", json=login_daten("Melder 1", "melder", "EA Brand"))
        aufnahme = sprich(melder, stt, "Feuer")

        def kaputt(*a, **kw):
            raise OSError("Datenträger voll")

        monkeypatch.setattr(ablage, "protokolliere", kaputt)
        r = melder.post("/api/messages", json=nachricht(anhaenge=[aufnahme]))
        assert r.status_code == 503 and "Einsatzablage" in r.json()["detail"]
        assert not (einsatz_ordner() / "0001_EA-Brand").exists()
        assert melder.get("/api/messages").json() == []

        monkeypatch.undo()
        r = melder.post("/api/messages", json=nachricht(anhaenge=[aufnahme]))  # erneut senden klappt
        assert r.status_code == 201 and r.json()["anhaenge"][0]["dateiname"] == "inhalt_1.webm"


def test_serverstart_raeumt_vorlaeufige_uploads_auf(app):
    rest = get_settings().vorlaeufig_dir / "7"
    rest.mkdir(parents=True)
    (rest / "x.webm").write_bytes(b"x")
    with TestClient(app):
        pass
    assert not rest.exists()


def test_serverstart_scheitert_bei_nicht_beschreibbarer_ablage(app, tmp_path, monkeypatch):
    (tmp_path / "datei").write_bytes(b"")
    monkeypatch.setattr(ablage, "wurzel", lambda: tmp_path / "datei" / "ablage")
    with pytest.raises(OSError), TestClient(app):
        pass


def _kurz_gesperrt(echt, mal: int = 2):
    fehler = iter([PermissionError(13, "gesperrt")] * mal)

    def gesperrt(*a, **kw):
        if f := next(fehler, None):
            raise f
        return echt(*a, **kw)

    return gesperrt


def test_absenden_wartet_kurze_dateisperre_ab(melder, monkeypatch):
    """Unter Windows hält der Virenscanner frisch geschriebene Dateien oft kurz offen."""
    monkeypatch.setattr(ablage.time, "sleep", lambda _: None)
    monkeypatch.setattr(Path, "rename", _kurz_gesperrt(Path.rename))
    assert melder.post("/api/messages", json=nachricht()).status_code == 201
    assert (einsatz_ordner() / "0001_EA-Brand" / "nachricht.txt").is_file()


def test_status_wartet_kurze_dateisperre_ab(melder, elw, monkeypatch):
    nid = melder.post("/api/messages", json=nachricht()).json()["id"]
    monkeypatch.setattr(ablage.time, "sleep", lambda _: None)
    monkeypatch.setattr(ablage.os, "replace", _kurz_gesperrt(os.replace))
    assert elw.put(f"/api/messages/{nid}/status", json={"status": "erledigt"}).status_code == 200
    n_ordner = einsatz_ordner() / "0001_EA-Brand"
    assert json.loads((n_ordner / "nachricht.json").read_text(encoding="utf-8"))["status"] == "erledigt"


def test_dauerhafte_dateisperre_meldet_verstaendlichen_fehler(melder, elw, monkeypatch):
    nid = melder.post("/api/messages", json=nachricht()).json()["id"]
    monkeypatch.setattr(ablage.time, "sleep", lambda _: None)
    monkeypatch.setattr(ablage.os, "replace", _kurz_gesperrt(os.replace, mal=99))
    r = elw.put(f"/api/messages/{nid}/status", json={"status": "erledigt"})
    assert r.status_code == 503 and "Einsatzablage" in r.json()["detail"]
    monkeypatch.undo()
    assert elw.get(f"/api/messages/{nid}").json()["status"] == "neu"


def test_ordnername_ist_windows_tauglich():
    assert ablage.ordnername('EA "Brand": Nord/Süd?') == "EA-Brand-NordSüd"
    assert ablage.ordnername("...") == "ohne-Namen"


def test_status_landet_in_der_ablage(melder, elw):
    nid = melder.post("/api/messages", json=nachricht()).json()["id"]
    elw.put(f"/api/messages/{nid}/status", json={"status": "erledigt"})
    n_ordner = einsatz_ordner() / "0001_EA-Brand"
    assert json.loads((n_ordner / "nachricht.json").read_text(encoding="utf-8"))["status"] == "erledigt"
    zeilen = [json.loads(z) for z in (n_ordner / "protokoll.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [z["aktion"] for z in zeilen] == ["erstellt", "status"]
    assert zeilen[1]["name"] == "ELW" and zeilen[1]["aenderungen"]["status"] == {"alt": "neu", "neu": "erledigt"}


def test_status_antwort_behaelt_anhaenge(melder, elw, stt):
    aufnahme = sprich(melder, stt, "Feuer")
    nid = melder.post("/api/messages", json=nachricht(anhaenge=[aufnahme])).json()["id"]
    for status in ("erledigt", "erledigt"):  # beim zweiten Mal ohne Änderung
        r = elw.put(f"/api/messages/{nid}/status", json={"status": status}).json()
        assert r["status"] == "erledigt" and len(r["anhaenge"]) == 1 and r["von_name"] == "Melder 1"


def test_status_behaelt_hinweis_auf_fehlende_anhaenge(melder, elw):
    nid = melder.post("/api/messages", json=nachricht(anhaenge=["0" * 32])).json()["id"]
    elw.put(f"/api/messages/{nid}/status", json={"status": "erledigt"})
    n_ordner = einsatz_ordner() / "0001_EA-Brand"
    assert json.loads((n_ordner / "nachricht.json").read_text(encoding="utf-8"))["fehlende_anhaenge"] == 1
    assert "1 Anhang/Anhänge kamen nicht an" in (n_ordner / "nachricht.txt").read_text(encoding="utf-8")


def test_status_fehler_beim_ablegen_bleibt_konsistent(app, melder, monkeypatch):
    nid = melder.post("/api/messages", json=nachricht()).json()["id"]
    with TestClient(app, raise_server_exceptions=False) as elw:
        elw.post("/api/auth/login", json=login_daten("ELW", "elw", "ELW"))

        def kaputt(*a, **kw):
            raise OSError("Datenträger voll")

        monkeypatch.setattr(ablage, "protokolliere", kaputt)
        assert elw.put(f"/api/messages/{nid}/status", json={"status": "erledigt"}).status_code == 503
        monkeypatch.undo()
        assert elw.get(f"/api/messages/{nid}").json()["status"] == "neu"
        assert len(elw.get(f"/api/messages/{nid}/audit").json()) == 1
    n_ordner = einsatz_ordner() / "0001_EA-Brand"
    assert json.loads((n_ordner / "nachricht.json").read_text(encoding="utf-8"))["status"] == "neu"


# --- Einsatz öffnen und Neuaufbau (Phase 5) ---


def test_vorlaeufige_uploads_liegen_nicht_in_der_ablage(melder, stt):
    sprich(melder, stt, "Feuer")
    assert list(get_settings().vorlaeufig_dir.rglob("*.json"))
    assert not list(get_settings().ablage_root.rglob("*.json"))


def test_neuaufbau_nach_geloeschtem_ordner(melder, elw, stt, monkeypatch, tmp_path):
    aufnahme = sprich(melder, stt, "Feuer")
    nid = melder.post("/api/messages", json=nachricht(anhaenge=[aufnahme])).json()["id"]
    assert elw.put(f"/api/messages/{nid}/status", json={"status": "erledigt"}).status_code == 200

    # Neuer Ordner: wie „In neuem Ordner fortsetzen“ im Startfenster
    monkeypatch.setenv("MELDI_ABLAGE_DIR", str(tmp_path / "neu"))
    get_settings.cache_clear()
    with new_session() as db:
        einsatz = db.get(Einsatz, 1)
        assert message_service.ablage_neu_aufbauen(db, einsatz) == 1
        assert message_service.ablage_neu_aufbauen(db, einsatz) == 0  # wiederholbar

    n_ordner = get_settings().ablage_root / einsatz.ablage_ordner / "0001_EA-Brand"
    daten = json.loads((n_ordner / "nachricht.json").read_text(encoding="utf-8"))
    assert daten["status"] == "erledigt" and len(daten["fehlende_dateien"]) == 1
    assert "fehlen im Ordner" in (n_ordner / "nachricht.txt").read_text(encoding="utf-8")
    zeilen = [json.loads(z) for z in (n_ordner / "protokoll.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [z["aktion"] for z in zeilen] == ["erstellt", "status", "ablage_neu_aufgebaut"]

    # Nummerierung läuft weiter, Status lässt sich weiter setzen
    assert melder.post("/api/messages", json=nachricht()).json()["lfd_nr"] == 2
    assert elw.put(f"/api/messages/{nid}/status", json={"status": "neu"}).status_code == 200
    daten = json.loads((n_ordner / "nachricht.json").read_text(encoding="utf-8"))
    assert daten["status"] == "neu" and len(daten["fehlende_dateien"]) == 1


# --- Mehrere Formulare je Anmeldung (Offline-Puffer) ---------------------------------------------------------

def foto_hochladen(client, sende_id: str | None = None) -> str:
    puffer = io.BytesIO()
    Image.new("RGB", (20, 20), "red").save(puffer, "JPEG")
    daten = {"sende_id": sende_id} if sende_id else {}
    r = client.post("/api/uploads/foto", data=daten, files={"datei": ("f.jpg", puffer.getvalue(), "image/jpeg")})
    assert r.status_code == 201, r.text
    return r.json()["foto_id"]


def test_absenden_verwirft_nur_uploads_des_eigenen_formulars_und_alter_ohne_sende_id(melder, stt):
    # Formular X wartet noch, Formular Y wird abgesendet
    fremd_foto = foto_hochladen(melder, "formular-x-0001")
    fremd_aufnahme = sprich(melder, stt, "Wartet", sende_id="formular-x-0001")
    alt_ohne = sprich(melder, stt, "Alter Client")  # ohne sende_id, vor dem Absenden hochgeladen
    uebrig = sprich(melder, stt, "Neu eingesprochen", sende_id="formular-y-0001")  # nicht übernommen
    eigen = foto_hochladen(melder, "formular-y-0001")

    r = melder.post("/api/messages", json=nachricht(anhaenge=[eigen], sende_id="formular-y-0001"))
    assert r.status_code == 201 and r.json()["fehlende_anhaenge"] == 0

    d = get_settings().vorlaeufig_dir / "1"
    uebrig_ids = {p.stem for p in d.glob("*.json")}
    assert uebrig_ids == {fremd_foto, fremd_aufnahme}  # X bleibt, alles von Y und ohne sende_id ist weg
    assert alt_ohne not in uebrig_ids and uebrig not in uebrig_ids
    # X lässt sich danach noch absenden, mit allen Anhängen
    n = melder.post("/api/messages", json=nachricht(anhaenge=[fremd_foto, fremd_aufnahme], sende_id="formular-x-0001"))
    assert n.status_code == 201 and n.json()["fehlende_anhaenge"] == 0 and len(n.json()["anhaenge"]) == 2


def test_absenden_ohne_sende_id_verwirft_wie_bisher_nur_aeltere_ohne_sende_id(melder, stt):
    ohne = sprich(melder, stt, "Alt")
    mit = sprich(melder, stt, "Formular X", sende_id="formular-x-0001")
    melder.post("/api/messages", json=nachricht())
    assert {p.stem for p in (get_settings().vorlaeufig_dir / "1").glob("*.json")} == {mit}
    assert ohne not in vorlaeufig()


def test_upload_mit_ungueltiger_sende_id_ergibt_422(melder, stt):
    stt.next_text = "x"
    r = melder.post("/api/speech/transcribe", data={"field": "inhalt", "sende_id": "../x"},
                    files={"audio": ("a.webm", b"audio", "audio/webm")})
    assert r.status_code == 422
    r = melder.post("/api/uploads/foto", data={"sende_id": "kurz"}, files={"datei": ("f.jpg", b"x", "image/jpeg")})
    assert r.status_code == 422


def test_streng_ohne_fehlende_anhaenge_wird_angelegt(melder, stt):
    aufnahme = sprich(melder, stt, "Feuer")
    r = melder.post("/api/messages", json=nachricht(anhaenge=[aufnahme], anhaenge_streng=True))
    assert r.status_code == 201 and r.json()["fehlende_anhaenge"] == 0


def test_streng_mit_fehlendem_anhang_ergibt_409_und_legt_nichts_an(melder, elw, stt):
    eigen = sprich(melder, stt, "Feuer")
    weg = "0" * 32
    r = melder.post("/api/messages", json=nachricht(
        anhaenge=[eigen, weg, "1" * 32, weg], anhaenge_streng=True, sende_id="streng-0001"
    ))
    assert r.status_code == 409
    assert isinstance(r.json()["detail"], str)
    assert r.json()["fehlende"] == [weg, "1" * 32]
    assert elw.get("/api/messages").json() == []
    assert not [p for p in get_settings().ablage_root.iterdir() if p.name != ablage.SENDEN]
    assert vorlaeufig() != []  # der vorhandene Upload bleibt für den nächsten Versuch
    # Ohne streng kommt dieselbe Nachricht an und meldet die fehlenden
    ok = melder.post("/api/messages", json=nachricht(anhaenge=[eigen, weg], sende_id="streng-0001"))
    assert ok.status_code == 201 and ok.json()["fehlende_anhaenge"] == 1


def test_streng_mit_fremdem_anhang_ergibt_409(melder, melder2, stt):
    fremd = sprich(melder2, stt, "Feuer")
    r = melder.post("/api/messages", json=nachricht(anhaenge=[fremd], anhaenge_streng=True))
    assert r.status_code == 409 and r.json()["fehlende"] == [fremd]


def test_wiederholte_sende_id_prueft_auch_streng_nicht_noch_einmal(melder, stt):
    aufnahme = sprich(melder, stt, "Feuer")
    body = nachricht(anhaenge=[aufnahme], anhaenge_streng=True, sende_id="streng-0002")
    assert melder.post("/api/messages", json=body).status_code == 201
    # Der Upload ist übernommen und damit weg: Die Wiederholung ist trotzdem 200, nicht 409
    zweite = melder.post("/api/messages", json=body)
    assert zweite.status_code == 200 and zweite.json()["lfd_nr"] == 1


# --- Keine falschen Zeilen in nachricht.txt -----------------------------------------------------------------

FALSCHE_ZEILE = "Eingang ELW:      01.01.2020 00:00:00"
UMBRUECHE = ["\n", "\r\n", "\u2028", "\x85"]
UMBRUCH_NAMEN = ["lf", "crlf", "u2028", "x85"]
KOPF = [
    "Nachricht Nr. 1", "Einsatz", "Von", "An", "Eingang ELW", "Erfasst (Handy)", "Eingabe An", "Eingabe Inhalt", "Inhalt",
]


def erste_nachricht(datei: str) -> str:
    (n_ordner,) = einsatz_ordner().glob("0001_*")
    return (n_ordner / datei).read_text(encoding="utf-8")


def nicht_eingerueckt(txt: str) -> list[str]:
    """Feldnamen aller nicht eingerückten Zeilen. Diese Zeilen dürfen nur von Meldi stammen."""
    return [z.split(":")[0] for z in txt.splitlines() if z and not z.startswith("  ")]


@pytest.mark.parametrize("umbruch", UMBRUECHE, ids=UMBRUCH_NAMEN)
def test_umbruch_im_empfaenger_erzeugt_keine_falsche_zeile_in_der_ablage(melder, umbruch):
    assert melder.post("/api/messages", json=nachricht(an=f"ELW{umbruch}{FALSCHE_ZEILE}")).status_code == 201
    txt = erste_nachricht("nachricht.txt")
    eingang = [z for z in txt.splitlines() if z.startswith("Eingang ELW:")]
    assert len(eingang) == 1 and "2020" not in eingang[0]
    assert f"An:               ELW {FALSCHE_ZEILE}" in txt.splitlines()
    assert nicht_eingerueckt(txt) == KOPF


@pytest.mark.parametrize("umbruch", UMBRUECHE, ids=UMBRUCH_NAMEN)
def test_umbruch_in_name_und_funktion_erzeugt_keine_zusatzzeile_in_der_ablage(app, umbruch):
    daten = login_daten(f"Melder{umbruch}{FALSCHE_ZEILE}", "melder", f"EA{umbruch}Brand")
    with TestClient(app) as c:
        assert c.post("/api/auth/login", json=daten).status_code == 200
        assert c.post("/api/messages", json=nachricht()).status_code == 201
    txt = erste_nachricht("nachricht.txt")
    assert f"Von:              EA Brand (Melder {FALSCHE_ZEILE})" in txt.splitlines()
    eingang = [z for z in txt.splitlines() if z.startswith("Eingang ELW:")]
    assert len(eingang) == 1 and "2020" not in eingang[0]
    assert nicht_eingerueckt(txt) == KOPF


@pytest.mark.parametrize("umbruch", UMBRUECHE, ids=UMBRUCH_NAMEN)
def test_umbruch_in_rohtext_und_modell_faelscht_die_textdatei_nicht_und_bleibt_in_der_json(melder, umbruch):
    roh, modell = f"feuer{umbruch}{FALSCHE_ZEILE}", f"m{umbruch}{FALSCHE_ZEILE}"
    eingabe = {feld: {"art": "sprache", "rohtext": roh, "modell": modell} for feld in ("an", "inhalt")}
    assert melder.post("/api/messages", json=nachricht(eingabe=eingabe)).status_code == 201
    txt = erste_nachricht("nachricht.txt")
    assert nicht_eingerueckt(txt) == [*KOPF, "Spracherkennung (Rohtext)"]
    zeilen = txt.splitlines()
    assert f"Eingabe An:       Sprache (Modell m {FALSCHE_ZEILE})" in zeilen
    assert f"Eingabe Inhalt:   Sprache (Modell m {FALSCHE_ZEILE})" in zeilen
    assert f"  An: feuer {FALSCHE_ZEILE}" in zeilen and f"  Inhalt: feuer {FALSCHE_ZEILE}" in zeilen
    daten = json.loads(erste_nachricht("nachricht.json"))
    for feld in ("an", "inhalt"):
        assert daten["eingabe"][feld]["rohtext"] == roh and daten["eingabe"][feld]["modell"] == modell


@pytest.mark.parametrize("umbruch", UMBRUECHE, ids=UMBRUCH_NAMEN)
def test_umbruch_im_rohtext_einer_aufnahme_faelscht_die_textdatei_nicht(melder, stt, umbruch):
    roh = f"feuer{umbruch}{FALSCHE_ZEILE}"
    aufnahme = sprich(melder, stt, roh)
    assert melder.post("/api/messages", json=nachricht(anhaenge=[aufnahme])).status_code == 201
    txt = erste_nachricht("nachricht.txt")
    assert nicht_eingerueckt(txt) == [*KOPF, "Anhänge"]
    assert f"erkannt: „feuer {FALSCHE_ZEILE}“" in txt
    assert json.loads(erste_nachricht("nachricht.json"))["anhaenge"][0]["meta"]["rohtext"] == roh


@pytest.mark.parametrize("umbruch", UMBRUECHE, ids=UMBRUCH_NAMEN)
def test_mehrzeiliger_inhalt_steht_eingerueckt_in_der_textdatei(melder, umbruch):
    inhalt = f"Zeile 1{umbruch}{FALSCHE_ZEILE}"
    r = melder.post("/api/messages", json=nachricht(inhalt=inhalt))
    assert r.status_code == 201 and r.json()["inhalt"] == inhalt
    assert melder.get("/api/messages").json()[0]["inhalt"] == inhalt
    assert json.loads(erste_nachricht("nachricht.json"))["inhalt"] == inhalt
    txt = erste_nachricht("nachricht.txt")
    assert f"\nInhalt:\n  Zeile 1\n  {FALSCHE_ZEILE}\n" in txt
    assert nicht_eingerueckt(txt) == KOPF


def test_steuerzeichen_im_inhalt_werden_nur_in_der_textdatei_ersetzt(melder):
    inhalt = "Lage\x07\x1bstabil"
    assert melder.post("/api/messages", json=nachricht(inhalt=inhalt)).status_code == 201
    assert "\nInhalt:\n  Lage stabil\n" in erste_nachricht("nachricht.txt")
    assert json.loads(erste_nachricht("nachricht.json"))["inhalt"] == inhalt


def test_neuaufbau_macht_alte_eintraege_und_die_einsatzbezeichnung_einzeilig(melder, monkeypatch, tmp_path):
    assert melder.post("/api/messages", json=nachricht()).status_code == 201
    # So steht es in Datenbanken von vorher, und die Bezeichnung kommt aus dem Startfenster
    with new_session() as db:
        n = db.scalars(select(Nachricht)).one()
        n.an = f"ELW\n{FALSCHE_ZEILE}"
        n.von_funktion = f"EA\n{FALSCHE_ZEILE}"
        n.von_user.name = f"Alt\n{FALSCHE_ZEILE}"
        n.einsatz.bezeichnung = f"Brand\n{FALSCHE_ZEILE}"
        db.commit()

    monkeypatch.setenv("MELDI_ABLAGE_DIR", str(tmp_path / "neu"))
    get_settings.cache_clear()
    with new_session() as db:
        assert message_service.ablage_neu_aufbauen(db, db.get(Einsatz, 1)) == 1
        ordner = db.scalars(select(Nachricht)).one().ablage_ordner
    txt = (get_settings().ablage_root / ordner / "nachricht.txt").read_text(encoding="utf-8")
    assert nicht_eingerueckt(txt) == KOPF
    assert f"Einsatz:          Brand {FALSCHE_ZEILE}" in txt.splitlines()
    assert f"Von:              EA {FALSCHE_ZEILE} (Alt {FALSCHE_ZEILE})" in txt.splitlines()
    assert f"An:               ELW {FALSCHE_ZEILE}" in txt.splitlines()


# --- Grenzen für vorläufige Uploads ---------------------------------------------------------------------------


def lege_vor(data: bytes = b"x" * 10, anmeldung: int = 1) -> str:
    return ablage.vormerken(anmeldung, art="audio", feld="inhalt", ext="webm", data=data, meta={})


def meldung(groesse: int, anmeldung: int = 1) -> str | None:
    try:
        ablage.pruefe_platz(anmeldung, groesse)
    except ablage.SpeicherVoll as exc:
        return str(exc)
    return None


def freier_platz(monkeypatch, frei: int) -> list[Path]:
    """Ersetzt die Messung und merkt sich, an welchem Ordner gemessen wurde."""
    gemessen: list[Path] = []

    def messen(pfad: Path) -> tuple[int, int]:
        gemessen.append(pfad)
        if not pfad.exists():
            raise FileNotFoundError(pfad)
        return frei, 500 * 1024**3

    monkeypatch.setattr(ablage, "freier_platz", messen)
    return gemessen


def test_bytegrenze_zaehlt_alle_dateien_der_anmeldung(app, monkeypatch):
    lege_vor()
    belegt = sum(p.stat().st_size for p in (get_settings().vorlaeufig_dir / "1").iterdir())
    monkeypatch.setattr(ablage, "MAX_BYTES_JE_ANMELDUNG", belegt + 5)
    assert meldung(5) is None
    assert meldung(6) == "Zu viele Anhänge offen"
    assert meldung(belegt + 5, anmeldung=2) is None  # die Grenze gilt je Anmeldung
    assert meldung(belegt + 6, anmeldung=2) == "Zu viele Anhänge offen"


def test_anzahlgrenze_zaehlt_uploads_nicht_dateien(app, monkeypatch):
    lege_vor()
    monkeypatch.setattr(ablage, "MAX_UPLOADS_JE_ANMELDUNG", 2)
    assert meldung(1) is None
    lege_vor()
    assert meldung(1) == "Zu viele Anhänge offen"


def test_freier_platz_wird_am_naechsten_vorhandenen_ordner_gemessen(app, monkeypatch):
    gemessen = freier_platz(monkeypatch, ablage.MIN_FREI_BYTES + 10)
    assert meldung(10) is None
    assert meldung(11) == "Speicher im ELW voll"
    assert gemessen[-1].exists()
    assert gemessen[-1] in (get_settings().vorlaeufig_dir / "1").parents


@pytest.mark.parametrize("fehler", [PermissionError, OSError])
def test_unbekannter_freier_platz_lehnt_nicht_ab(app, monkeypatch, fehler):
    def messen(_pfad):
        raise fehler("nicht lesbar")

    monkeypatch.setattr(ablage, "freier_platz", messen)
    assert meldung(10) is None


@pytest.mark.parametrize("scheitert", ["write_bytes", "write_text"])
def test_schreibfehler_hinterlaesst_keine_dateien(app, monkeypatch, scheitert):
    lege_vor()
    vorher = vorlaeufig()

    def voll(self, *a, **kw):
        with self.open("wb") as f:
            f.write(b"angefangen")
        raise OSError("Platte voll")

    monkeypatch.setattr(Path, scheitert, voll)
    with pytest.raises(OSError, match="Platte voll"):
        lege_vor()
    assert vorlaeufig() == vorher


def test_nur_ordner_mit_zahlennamen_sind_anmeldungen(app):
    assert ablage.vorlaeufige_anmeldungen() == []
    wurzel = get_settings().vorlaeufig_dir
    for name in ("3", "12", "alt", "4b", "²"):
        (wurzel / name).mkdir(parents=True)
    (wurzel / "7").write_text("eine Datei, kein Ordner", encoding="utf-8")
    assert sorted(ablage.vorlaeufige_anmeldungen()) == [3, 12]


def test_verwerfen_loescht_den_ordner_nicht_waehrend_ein_upload_entsteht(app, monkeypatch):
    schreiben = Path.write_bytes
    nebenher: list[threading.Thread] = []

    def waehrenddessen(self: Path, data: bytes) -> int:
        # Der Ordner ist angelegt und noch leer: Genau jetzt räumt das Absenden eines anderen Formulars auf.
        nebenher.append(threading.Thread(target=ablage.verwerfen, args=(1,), kwargs={"ids": []}))
        nebenher[0].start()
        nebenher[0].join(timeout=0.5)  # mit Sperre wartet er bis nach dem Schreiben
        return schreiben(self, data)

    monkeypatch.setattr(Path, "write_bytes", waehrenddessen)
    upload = lege_vor()
    nebenher[0].join(timeout=5)
    assert not nebenher[0].is_alive()
    assert ablage.hole(1, upload) is not None
