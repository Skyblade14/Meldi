import ast
import json
import os
import re
import signal
import sqlite3
import subprocess
import sys
import textwrap
import threading
import time
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.config import PROJECT_DIR
from app.starter import farben
from app.starter import ordner as o
from app.starter import prozesse as p
from app.starter import verbindung as v
from app.starter import zertifikat as z
from app.starter.ordner import OrdnerArt, Startauftrag
from app.starter.verbindung import Verbindung

KENNUNG = "a" * 32


def _lege_db_an(data_dir: Path, kennung: str, bezeichnung="Brand", naechste=8, ende=None, wal=True) -> Path:
    db = o.einsatz_db(data_dir, kennung)
    db.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(db)
    if wal:
        con.execute("PRAGMA journal_mode=WAL")
    con.execute("CREATE TABLE einsatz (id INTEGER PRIMARY KEY, bezeichnung, beginn, ende, naechste_lfd_nr)")
    con.execute("INSERT INTO einsatz (bezeichnung, beginn, ende, naechste_lfd_nr) VALUES (?, ?, ?, ?)",
                (bezeichnung, "2026-11-07 14:32:00.000000", ende, naechste))
    con.commit()
    con.close()
    return db


def _einsatzordner(tmp_path: Path, kennung=KENNUNG, bezeichnung="Brand") -> Path:
    ordner = tmp_path / "nas" / "einsatz"
    ordner.mkdir(parents=True)
    o.schreibe_kennung(ordner, kennung, bezeichnung, datetime(2026, 11, 7, 14, 32, tzinfo=UTC))
    return ordner


# --- Ordner erkennen ---------------------------------------------------------------------------------------


def test_analyse_nicht_existierend_ist_neu(tmp_path):
    assert o.analysiere(tmp_path, tmp_path / "gibtsnicht").art == OrdnerArt.NEU


def test_analyse_leer_ist_neu(tmp_path):
    ordner = tmp_path / "leer"
    ordner.mkdir()
    assert o.analysiere(tmp_path, ordner).art == OrdnerArt.NEU


def test_analyse_fremder_ordner(tmp_path):
    ordner = tmp_path / "fremd"
    ordner.mkdir()
    (ordner / "urlaub.jpg").write_bytes(b"x")
    a = o.analysiere(tmp_path, ordner)
    assert a.art == OrdnerArt.FREMD
    assert o.vorschlag(a, None).rueckfrage


def test_analyse_datei_statt_ordner(tmp_path):
    datei = tmp_path / "datei"
    datei.write_bytes(b"x")
    assert o.analysiere(tmp_path, datei).art == OrdnerArt.UNBRAUCHBAR


def test_analyse_vorhanden_liest_db(tmp_path):
    ordner = _einsatzordner(tmp_path, bezeichnung="Name aus Kennung")
    _lege_db_an(tmp_path, KENNUNG, bezeichnung="Name aus DB", naechste=8)
    a = o.analysiere(tmp_path, ordner)
    assert a.art == OrdnerArt.VORHANDEN
    assert (a.einsatz.bezeichnung, a.einsatz.nachrichten) == ("Name aus DB", 7)
    assert a.einsatz.beginn == datetime(2026, 11, 7, 14, 32, tzinfo=UTC)
    v = o.vorschlag(a, None)
    assert v.knopf == "Einsatz fortsetzen" and v.name_gesperrt and v.erlaubt


def test_analyse_liest_db_waehrend_server_sie_offen_haelt(tmp_path):
    ordner = _einsatzordner(tmp_path)
    db = _lege_db_an(tmp_path, KENNUNG, naechste=3)
    offen = sqlite3.connect(db)
    offen.execute("UPDATE einsatz SET naechste_lfd_nr = 5")
    offen.commit()
    try:
        assert o.analysiere(tmp_path, ordner).einsatz.nachrichten == 4
    finally:
        offen.close()


def test_analyse_db_ohne_schema_nutzt_kennung(tmp_path):
    ordner = _einsatzordner(tmp_path, bezeichnung="Aus Kennung")
    db = o.einsatz_db(tmp_path, KENNUNG)
    db.parent.mkdir(parents=True)
    sqlite3.connect(db).close()
    db.write_bytes(b"")
    a = o.analysiere(tmp_path, ordner)
    assert a.art == OrdnerArt.VORHANDEN
    assert (a.einsatz.bezeichnung, a.einsatz.nachrichten) == ("Aus Kennung", 0)


def test_analyse_db_fehlt_bei_vorhandenen_nachrichten(tmp_path):
    ordner = _einsatzordner(tmp_path)
    (ordner / "2026-11-07_1432_Brand_E1").mkdir()
    a = o.analysiere(tmp_path, ordner)
    assert a.art == OrdnerArt.DB_FEHLT
    assert not o.vorschlag(a, None).erlaubt
    with pytest.raises(ValueError):
        o.vorbereiten(tmp_path, a, None, "egal")


def test_analyse_nur_kennung_ohne_db_ist_fortsetzbar(tmp_path):
    """Start abgebrochen, bevor der Server die Datenbank anlegen konnte."""
    assert o.analysiere(tmp_path, _einsatzordner(tmp_path)).art == OrdnerArt.VORHANDEN


@pytest.mark.parametrize("inhalt", [
    "kein json", "[]", '{"kennung": "abc", "bezeichnung": "x"}',
    json.dumps({"kennung": "../../boese", "bezeichnung": "x"}),
])
def test_beschaedigte_kennung_ist_nicht_neu(tmp_path, inhalt):
    ordner = tmp_path / "x"
    ordner.mkdir()
    (ordner / o.KENNUNGSDATEI).write_text(inhalt, encoding="utf-8")
    a = o.analysiere(tmp_path, ordner)
    assert a.art == OrdnerArt.UNBRAUCHBAR
    assert not o.vorschlag(a, None).erlaubt


# --- Vorbereiten -------------------------------------------------------------------------------------------


def test_neuer_einsatz_schreibt_kennung_und_merkt_ordner(tmp_path):
    ordner = tmp_path / "nas" / "neu"
    auftrag = o.neuer_einsatz(tmp_path, ordner, "  B3 Hauptstr. 5 ")
    assert auftrag.bezeichnung == "B3 Hauptstr. 5" and not auftrag.neu_aufbauen
    assert len(auftrag.kennung) == 32
    k = o.lies_kennung(ordner)
    assert (k.kennung, k.bezeichnung) == (auftrag.kennung, auftrag.bezeichnung)
    assert k.beginn.tzinfo is not None
    assert [e.name for e in ordner.iterdir()] == [o.KENNUNGSDATEI]  # keine Reste
    bekannt = o.bekannte_einsaetze(tmp_path)
    assert [(e.kennung, e.ordner, e.ordner_fehlt) for e in bekannt] == [(auftrag.kennung, ordner, False)]


@pytest.mark.parametrize("name", ["", "   ", "x" * 201])
def test_neuer_einsatz_prueft_namen(tmp_path, name):
    with pytest.raises(ValueError):
        o.neuer_einsatz(tmp_path, tmp_path / "n", name)
    assert not (tmp_path / "n").exists()


def test_fortsetzen_behaelt_kennung(tmp_path):
    ordner = _einsatzordner(tmp_path)
    _lege_db_an(tmp_path, KENNUNG)
    auftrag = o.vorbereiten(tmp_path, o.analysiere(tmp_path, ordner), None, "wird ignoriert")
    assert (auftrag.kennung, auftrag.bezeichnung, auftrag.neu_aufbauen) == (KENNUNG, "Brand", False)
    assert o.lies_kennung(ordner).kennung == KENNUNG


def test_bekannte_einsaetze_erkennt_fehlenden_ordner_und_sortiert(tmp_path):
    alt = o.neuer_einsatz(tmp_path, tmp_path / "alt", "Alt")
    time.sleep(0.01)
    neu = o.neuer_einsatz(tmp_path, tmp_path / "neu", "Neu")
    (tmp_path / "alt" / o.KENNUNGSDATEI).unlink()
    (tmp_path / "alt").rmdir()
    bekannt = o.bekannte_einsaetze(tmp_path)
    assert [e.kennung for e in bekannt] == [neu.kennung, alt.kennung]
    assert [e.ordner_fehlt for e in bekannt] == [False, True]


def test_bekannte_einsaetze_ohne_verzeichnis(tmp_path):
    assert o.bekannte_einsaetze(tmp_path) == []


def test_bekannte_einsaetze_ignoriert_fremde_verzeichnisse(tmp_path):
    (tmp_path / "einsaetze" / "kein-einsatz").mkdir(parents=True)
    (tmp_path / "einsaetze" / KENNUNG).mkdir()
    assert o.bekannte_einsaetze(tmp_path) == []


def test_in_neuem_ordner_fortsetzen(tmp_path):
    _lege_db_an(tmp_path, KENNUNG, naechste=8)
    o.merke_einsatz(tmp_path, KENNUNG, tmp_path / "weg", "Brand", None)
    umzug = o.bekannte_einsaetze(tmp_path)[0]
    assert umzug.ordner_fehlt and umzug.nachrichten == 7

    a = o.analysiere(tmp_path, tmp_path / "ersatz")
    v = o.vorschlag(a, umzug)
    assert (v.knopf, v.erlaubt, v.name_gesperrt, v.bezeichnung) == ("In neuem Ordner fortsetzen", True, True, "Brand")
    auftrag = o.vorbereiten(tmp_path, a, umzug, "egal")
    assert auftrag.neu_aufbauen and auftrag.kennung == KENNUNG
    assert o.kennung_vorhanden(tmp_path / "ersatz", KENNUNG)
    assert o.bekannte_einsaetze(tmp_path)[0].ordner == tmp_path / "ersatz"


def test_umzug_in_ordner_eines_anderen_einsatzes_verboten(tmp_path):
    ordner = _einsatzordner(tmp_path, kennung="b" * 32)
    (ordner / "0001").mkdir()
    umzug = o.EinsatzInfo(KENNUNG, "Brand")
    a = o.analysiere(tmp_path, ordner)
    assert not o.vorschlag(a, umzug).erlaubt
    with pytest.raises(ValueError):
        o.vorbereiten(tmp_path, a, umzug, "egal")
    with pytest.raises(ValueError):
        o.in_neuem_ordner_fortsetzen(tmp_path, umzug, ordner)


def test_umzug_ordner_wieder_da_wird_normal_fortgesetzt(tmp_path):
    ordner = _einsatzordner(tmp_path)
    _lege_db_an(tmp_path, KENNUNG)
    a = o.analysiere(tmp_path, ordner)
    umzug = o.EinsatzInfo(KENNUNG, "Brand")
    assert o.vorschlag(a, umzug).knopf == "Einsatz fortsetzen"
    assert not o.vorbereiten(tmp_path, a, umzug, "egal").neu_aufbauen


def test_kennung_vorhanden_falscher_einsatz_und_geloescht(tmp_path):
    ordner = _einsatzordner(tmp_path)
    assert o.kennung_vorhanden(ordner, KENNUNG)
    assert not o.kennung_vorhanden(ordner, "b" * 32)
    (ordner / o.KENNUNGSDATEI).unlink()
    assert not o.kennung_vorhanden(ordner, KENNUNG)


def test_pruefe_beschreibbar_legt_an_und_hinterlaesst_nichts(tmp_path):
    ordner = tmp_path / "a" / "b"
    o.pruefe_beschreibbar(ordner)
    assert list(ordner.iterdir()) == []


def test_pruefe_beschreibbar_scheitert_an_datei(tmp_path):
    (tmp_path / "datei").write_bytes(b"")
    with pytest.raises(OSError):
        o.pruefe_beschreibbar(tmp_path / "datei" / "unter")


# --- Prozesse ----------------------------------------------------------------------------------------------


def _befehl(tmp_path: Path, code: str, name="server") -> p.Befehl:
    skript = tmp_path / f"{name}.py"
    skript.write_text(textwrap.dedent(code), encoding="utf-8")
    return p.Befehl(name, [sys.executable, "-u", str(skript)], {}, tmp_path)


LAEUFT = "import time\nprint('gestartet', flush=True)\ntime.sleep(60)\n"
STIRBT = "import sys\nprint('kaputt', flush=True)\nsys.exit(3)\n"


def _warte_bis(bedingung, frist=5.0) -> None:
    ende = time.monotonic() + frist
    while not bedingung():
        assert time.monotonic() < ende, "Bedingung nicht rechtzeitig erfüllt"
        time.sleep(0.02)


def test_kind_starten_loggen_stoppen(tmp_path):
    kind = p.Kind(_befehl(tmp_path, LAEUFT), tmp_path / "logs")
    assert not kind.laeuft and kind.exitcode is None
    kind.starte()
    try:
        assert kind.laeuft
        _warte_bis(lambda: b"gestartet" in kind.logdatei.read_bytes())
    finally:
        kind.stoppe(5)
    assert not kind.laeuft and kind.exitcode is not None
    assert b"--- Start" in kind.logdatei.read_bytes()


def test_kind_absturz_wird_erkannt(tmp_path):
    kind = p.Kind(_befehl(tmp_path, STIRBT), tmp_path / "logs")
    kind.starte()
    _warte_bis(lambda: not kind.laeuft)
    assert kind.exitcode == 3
    kind.stoppe(1)  # bereits beendet: kein Fehler


@pytest.mark.skipif(sys.platform == "win32", reason="SIGTERM lässt sich unter Windows nicht ignorieren")
def test_kind_ignoriert_terminate_wird_gekillt(tmp_path):
    code = f"""
    import signal, time
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    print('bereit', flush=True)
    time.sleep(60)
    """
    kind = p.Kind(_befehl(tmp_path, code), tmp_path / "logs")
    kind.starte()
    _warte_bis(lambda: b"bereit" in kind.logdatei.read_bytes())
    kind.stoppe(0.3)
    assert kind.exitcode == -signal.SIGKILL


def test_kind_log_wird_angehaengt(tmp_path):
    kind = p.Kind(_befehl(tmp_path, STIRBT), tmp_path / "logs")
    for _ in range(2):
        kind.starte()
        _warte_bis(lambda: not kind.laeuft)
    assert kind.logdatei.read_bytes().count(b"--- Start") == 2


def test_dienste_ohne_caddy_laufen_mit_hinweis(tmp_path):
    d = p.Dienste(_befehl(tmp_path, LAEUFT), None, tmp_path / "logs", "192.168.8.10")
    d.starten()
    try:
        assert d.server.laeuft and not d.abgestuerzt
        assert d.caddy_fehler and d.adresse == "http://localhost:8000/"
    finally:
        d.stoppen(5)


def test_adresse_folgt_dem_zustand_von_caddy(tmp_path):
    server = _befehl(tmp_path, LAEUFT)
    caddy = p.Befehl("caddy", server.kommando, server.umgebung, server.cwd)
    d = p.Dienste(server, caddy, tmp_path / "logs", "192.168.8.10")
    d.starten()
    try:
        assert d.adresse == "https://192.168.8.10/"
        d.caddy.stoppe(5)
        assert d.adresse == "http://localhost:8000/"
    finally:
        d.stoppen(5)


def test_dienste_caddy_nicht_startbar_server_laeuft_weiter(tmp_path):
    kaputt = p.Befehl("caddy", [str(tmp_path / "gibtsnicht")], {}, tmp_path)
    d = p.Dienste(_befehl(tmp_path, LAEUFT), kaputt, tmp_path / "logs")
    d.starten()
    try:
        assert d.server.laeuft and d.caddy_fehler
    finally:
        d.stoppen(5)


def test_dienste_neu_starten_nur_abgestuerzte(tmp_path):
    marke = tmp_path / "marke"
    # Erster Lauf stirbt, zweiter bleibt am Leben.
    code = f"""
    import pathlib, sys, time
    marke = pathlib.Path({str(marke)!r})
    if not marke.exists():
        marke.write_text('1')
        sys.exit(1)
    time.sleep(60)
    """
    caddy = _befehl(tmp_path, LAEUFT, name="caddy")
    d = p.Dienste(_befehl(tmp_path, code), caddy, tmp_path / "logs")
    d.starten()
    try:
        _warte_bis(lambda: not d.server.laeuft)
        assert d.abgestuerzt and d.caddy.laeuft
        vorher = d.caddy._prozess.pid
        d.neu_starten()
        assert d.server.laeuft and not d.abgestuerzt
        assert d.caddy._prozess.pid == vorher
    finally:
        d.stoppen(5)
    assert not d.server.laeuft and not d.caddy.laeuft


def test_starter_sperre_verhindert_zweiten_start(tmp_path):
    erste, zweite = p.StarterSperre(tmp_path), p.StarterSperre(tmp_path)
    assert erste.erwerben()
    assert not zweite.erwerben()
    erste.freigeben()
    assert zweite.erwerben()
    zweite.freigeben()


def test_starter_sperre_endet_mit_dem_prozess(tmp_path):
    code = f"""
    import pathlib, sys, time
    from app.starter.prozesse import StarterSperre
    sperre = StarterSperre(pathlib.Path({str(tmp_path)!r}))
    assert sperre.erwerben()
    print('gesperrt', flush=True)
    time.sleep(60)
    """
    kind = subprocess.Popen([sys.executable, "-c", textwrap.dedent(code)], stdout=subprocess.PIPE)
    try:
        assert kind.stdout.readline().strip() == b"gesperrt"
        assert not p.StarterSperre(tmp_path).erwerben()
    finally:
        kind.kill()
        kind.wait()
        kind.stdout.close()
    # Windows gibt Byte-Sperren nach dem Prozessende mit kurzer Verzögerung frei, deshalb wird gewartet.
    erworben = []

    def sperre_frei() -> bool:
        sperre = p.StarterSperre(tmp_path)
        if sperre.erwerben():
            erworben.append(sperre)
        return bool(erworben)

    _warte_bis(sperre_frei)
    erworben[0].freigeben()


def test_server_umgebung(tmp_path):
    auftrag = Startauftrag(KENNUNG, "Brand", tmp_path / "nas")
    u = p.server_umgebung(tmp_path, auftrag, {"PATH": "x", "MELDI_ABLAGE_NEU_AUFBAUEN": "true"})
    assert u["PATH"] == "x"
    assert u["MELDI_EINSATZ_KENNUNG"] == KENNUNG
    assert u["MELDI_EINSATZ_BEZEICHNUNG"] == "Brand"
    assert u["MELDI_ABLAGE_DIR"] == str(tmp_path / "nas")
    assert u["MELDI_STT_MODEL_DIR"] == str(tmp_path / "models")
    assert u["MELDI_STT_LOCAL_FILES_ONLY"] == "true"
    assert u["HF_HUB_OFFLINE"] == "1" and u["HF_HUB_DISABLE_TELEMETRY"] == "1"
    assert "MELDI_ABLAGE_NEU_AUFBAUEN" not in u  # veralteter Wert aus der Umgebung darf nichts neu aufbauen


def test_server_umgebung_mit_token_und_adresse(tmp_path):
    auftrag = Startauftrag(KENNUNG, "Brand", tmp_path)
    u = p.server_umgebung(tmp_path, auftrag, {}, token="t", adresse="https://192.168.8.10/")
    assert u["MELDI_STARTER_TOKEN"] == "t"
    assert u["MELDI_ADRESSE"] == "https://192.168.8.10"


def test_server_umgebung_ohne_adresse_setzt_das_kennzeichen(tmp_path):
    auftrag = Startauftrag(KENNUNG, "Brand", tmp_path)
    u = p.server_umgebung(tmp_path, auftrag, {"MELDI_ADRESSE": "http://alt"}, adresse=None)
    assert u["MELDI_ADRESSE"] == "" and u["MELDI_ADRESSE_FEHLT"] == "true"
    # Mit Adresse nie ein Kennzeichen, auch kein altes aus der Umgebung des Startfensters
    u = p.server_umgebung(tmp_path, auftrag, {"MELDI_ADRESSE_FEHLT": "true"}, adresse="https://192.168.8.10/")
    assert u["MELDI_ADRESSE"] == "https://192.168.8.10" and "MELDI_ADRESSE_FEHLT" not in u


@pytest.mark.parametrize("mit_caddy", [True, False])
def test_token_nur_beim_server_und_adresse_wie_angezeigt(tmp_path, monkeypatch, mit_caddy):
    monkeypatch.setattr(p, "meldi_host", lambda: "192.168.8.10")
    monkeypatch.setattr(p, "caddy_kommando", lambda *_: [sys.executable, "-c", "pass"] if mit_caddy else None)
    monkeypatch.delenv("MELDI_STARTER_TOKEN", raising=False)
    d = p.dienste_fuer(tmp_path, Startauftrag(KENNUNG, "Brand", tmp_path / "nas"))
    assert len(d.token) >= 40
    assert d.server.befehl.umgebung["MELDI_STARTER_TOKEN"] == d.token
    assert "MELDI_STARTER_TOKEN" not in os.environ
    if mit_caddy:
        assert "MELDI_STARTER_TOKEN" not in d.caddy.befehl.umgebung
        d.caddy._prozess = SimpleNamespace(poll=lambda: None)  # läuft
    if mit_caddy:
        assert d.server.befehl.umgebung["MELDI_ADRESSE"] + "/" == d.adresse
    else:  # eigener Proxy ohne `adresse`: keine Adresse, die auf Handys taugte
        assert d.server.befehl.umgebung["MELDI_ADRESSE"] == "" and d.server.befehl.umgebung["MELDI_ADRESSE_FEHLT"] == "true"
    assert p.dienste_fuer(tmp_path, Startauftrag(KENNUNG, "Brand", tmp_path / "nas")).token != d.token


def test_caddy_erbt_kein_altes_token(tmp_path, monkeypatch):
    monkeypatch.setattr(p, "caddy_kommando", lambda *_: [sys.executable, "-c", "pass"])
    monkeypatch.setenv("MELDI_STARTER_TOKEN", "alt")
    d = p.dienste_fuer(tmp_path, Startauftrag(KENNUNG, "Brand", tmp_path / "nas"))
    assert "MELDI_STARTER_TOKEN" not in d.caddy.befehl.umgebung


def test_server_umgebung_neu_aufbauen(tmp_path):
    auftrag = Startauftrag(KENNUNG, "Brand", tmp_path, neu_aufbauen=True)
    assert p.server_umgebung(tmp_path, auftrag, {})["MELDI_ABLAGE_NEU_AUFBAUEN"] == "true"


def test_server_kommando(monkeypatch):
    monkeypatch.setattr(sys, "executable", "/venv/Scripts/pythonw.exe")
    kommando = p.server_kommando()
    assert Path(kommando[0]).name == "python.exe"
    assert kommando[1:] == [
        "-m", "uvicorn", "--factory", "app.main:create_app", "--host", "127.0.0.1", "--port", "8000",
        "--forwarded-allow-ips", "127.0.0.1",
    ]


def test_meldi_host_aus_umgebung():
    assert p.meldi_host({"MELDI_HOST": " 10.0.0.5 "}) == "10.0.0.5"


def test_meldi_host_ueberspringt_loopback(monkeypatch):
    monkeypatch.setattr(p.socket, "gethostbyname_ex", lambda _: ("h", [], ["127.0.1.1", "169.254.1.2", "192.168.8.10"]))
    assert p.meldi_host({}) == "192.168.8.10"


def test_meldi_host_ohne_adresse(monkeypatch):
    def fehler(_):
        raise OSError

    monkeypatch.setattr(p.socket, "gethostbyname_ex", fehler)
    assert p.meldi_host({}) == "localhost"


def test_health(tmp_path):
    class Antwort(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"ok": true, "stt_bereit": false}')

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Antwort)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        assert p.health(f"http://127.0.0.1:{server.server_port}/api/health") == {"ok": True, "stt_bereit": False}
    finally:
        server.shutdown()
        server.server_close()


def test_zugang_schickt_token_im_header():
    gesehen: list[str | None] = []

    class Antwort(BaseHTTPRequestHandler):
        def do_GET(self):
            gesehen.append(self.headers.get("X-Meldi-Starter"))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"melder": "https://h/melder/#z=m", "elw": "https://h/elw/#z=e"}')

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Antwort)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{server.server_port}/api/zugang/starter"
        assert p.zugang("geheim", url) == {"melder": "https://h/melder/#z=m", "elw": "https://h/elw/#z=e"}
    finally:
        server.shutdown()
        server.server_close()
    assert gesehen == ["geheim"]


def test_zugang_nicht_erreichbar():
    assert p.zugang("t", "http://127.0.0.1:9/api/zugang/starter", timeout=0.2) is None


def test_health_nicht_erreichbar():
    assert p.health("http://127.0.0.1:9/api/health", timeout=0.2) is None


def test_starter_laedt_weder_fastapi_noch_datenbank():
    code = (
        "import sys, app.starter.ordner, app.starter.prozesse, app.starter;"
        "boese = [m for m in sys.modules if m.split('.')[0] in ('fastapi', 'sqlalchemy')"
        " or m in ('app.db', 'app.models', 'tkinter')];"
        "print(boese); sys.exit(1 if boese else 0)"
    )
    ergebnis = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert ergebnis.returncode == 0, ergebnis.stdout + ergebnis.stderr


def test_farben_entsprechen_der_website():
    farben = pytest.importorskip("app.starter.farben")
    css = (PROJECT_DIR / "frontend" / "src" / "shared" / "style.css").read_text(encoding="utf-8")
    hell, dunkel = css.split("@media (prefers-color-scheme: dark)")
    paare = {
        "bg": farben.BG, "surface": farben.SURFACE, "text": farben.TEXT, "muted": farben.MUTED,
        "border": farben.BORDER, "accent": farben.ACCENT, "on-accent": farben.ON_ACCENT, "danger": farben.DANGER,
    }
    for name, paar in paare.items():
        muster = rf"--{name}:\s*(#[0-9a-fA-F]+)"
        assert (re.search(muster, hell).group(1), re.search(muster, dunkel).group(1)) == paar, name


def test_betriebsansicht_zeigt_adresse_datenpfad_und_schrift(tmp_path, monkeypatch):
    """Tk hält selbst keine Referenz auf Textvariablen: Eine nur lokal gehaltene StringVar lässt das Feld leer."""
    tk = pytest.importorskip("tkinter")
    ctk = pytest.importorskip("customtkinter")

    from app.starter import farben
    from app.starter.fenster import Fenster

    farben.anwenden()
    try:
        root = ctk.CTk()
    except tk.TclError:
        pytest.skip("kein Display")
    root.withdraw()
    try:
        ansicht = Fenster(root, tmp_path)
        ablage = tmp_path / "ablage"
        ansicht.auftrag = Startauftrag(KENNUNG, "Brand", ablage)
        ansicht.dienste = SimpleNamespace(
            server=SimpleNamespace(laeuft=False, exitcode=1, logdatei="server.log"),
            caddy=None,
            caddy_fehler=None,
            abgestuerzt=False,
            adresse="https://192.168.8.10/",
            host="192.168.8.10",
            token="t",
            zertifikat=None,
            caddy_laeuft=True,
            verbindung=Verbindung.LOKAL,
            ca_root=None,
            proxy=None,
        )
        ansicht.zeige_betrieb()
        ansicht._wird_beendet = True  # keine weiteren Takte

        kinder = ansicht.rahmen.winfo_children()
        felder = [kind.get() for kind in kinder if isinstance(kind, ctk.CTkEntry)]
        assert felder[0] == str(ablage)
        assert kinder[0].cget("font").cget("family") == ctk.ThemeManager.theme["CTkFont"]["family"]

        geoeffnet: list[str] = []
        monkeypatch.setattr("webbrowser.open", lambda url: geoeffnet.append(url) or True)
        oeffnen = next(kind for kind in kinder if isinstance(kind, ctk.CTkButton))
        oeffnen.invoke()
        assert geoeffnet == ["http://localhost:8000/"]  # ohne Code bis zur ersten Antwort des Servers, nie über Caddy

        ansicht._zugang = {"melder": "https://192.168.8.10/melder/#z=m", "elw": "https://192.168.8.10/elw/#z=e"}
        ansicht._aktualisiere()
        assert v.QR_HINWEIS in [k.cget("text") for k in kinder if isinstance(k, ctk.CTkLabel)]  # Verweis auf »Zugang«
        oeffnen.invoke()
        assert geoeffnet[-1] == "http://localhost:8000/elw/#z=e"  # auch wenn Caddy läuft
        assert ansicht.caddy_var.get() == "läuft, Lokal"
        assert _qr_bilder(ansicht.rahmen) == []  # die QR-Codes zeigt die ELW-Ansicht unter »Zugang«
        assert not [k for k in kinder if isinstance(k, ctk.CTkEntry) and "192.168.8.10" in k.get()]  # keine Adresse

        ansicht.dienste.caddy_laeuft = False
        ansicht.dienste.adresse = "http://localhost:8000/"
        ansicht._aktualisiere()
        oeffnen.invoke()
        assert geoeffnet[-1] == "http://localhost:8000/elw/#z=e"
    finally:
        root.destroy()



# --- Zertifikat über deSEC ---------------------------------------------------------------------------------

NAME = "meldi.beispiel.dedyn.io"
MOBIL = "mobil.beispiel.dedyn.io"
TOKEN = "geheim-Token_4711!"
JETZT = datetime.now(UTC)
STAGING_AUSSTELLER = "(STAGING) Ersatz Eggplant E1"
STAGING_URL = "https://acme-staging-v02.api.letsencrypt.org/directory"

FAKE_CADDY = """
import json, os, sys, time
from datetime import UTC, datetime, timedelta
from pathlib import Path

schluessel = ("DESEC_TOKEN", "MELDI_ACME_CA", "MELDI_HOST", "MELDI_HOSTS", "MELDI_CADDY_DIR", "MELDI_EMAIL_OPTION")
with open(os.environ["FAKE_CADDY_PROTOKOLL"], "a", encoding="utf-8") as f:
    f.write(json.dumps({"datei": sys.argv[1], "env": {k: os.environ.get(k) for k in schluessel}}) + "\\n")
print("caddy startet", flush=True)
art = os.environ.get("FAKE_CADDY", "holt")
if art == "stirbt":
    sys.exit(2)
ziel = os.environ.get("FAKE_CADDY_ZERTIFIKAT")
# Nur mit dem deSEC-Caddyfile holt Caddy etwas, mit dem lokalen schreibt er nichts in den Zertifikatsspeicher.
if art == "holt" and ziel and sys.argv[1].endswith("Caddyfile.desec"):
    time.sleep(float(os.environ.get("FAKE_CADDY_VERZOEGERUNG", "0")))
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    schl = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "meldi")])
    jetzt = datetime.now(UTC)
    zert = (
        x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(schl.public_key())
        .serial_number(x509.random_serial_number()).not_valid_before(jetzt - timedelta(hours=1))
        .not_valid_after(jetzt + timedelta(days=90))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(os.environ["MELDI_HOST"])]), critical=False)
        .sign(schl, hashes.SHA256())
    )
    Path(ziel).parent.mkdir(parents=True, exist_ok=True)
    Path(ziel).write_bytes(zert.public_bytes(serialization.Encoding.PEM))
    print("zertifikat abgelegt", flush=True)
time.sleep(60)
"""


def _einstellungen(data_dir: Path, **daten) -> Path:
    pfad = data_dir / "zertifikat.json"
    pfad.write_text(json.dumps({"namen": [NAME], "desec_token": TOKEN} | daten), encoding="utf-8")
    return pfad


def _zertifikat(
    data_dir: Path, namen=(NAME,), tage=89, ab_tage=1, kette=False, aussteller="Meldi Test", server=None
) -> z.Zertifikatsdaten:
    """Selbst signiert, Laufzeit relativ zu JETZT, abgelegt wie Caddy es tut (nur die .crt, den Schlüssel liest das
    Startfenster nie). Mit `kette` folgt ein zweites Zertifikat wie das Zwischenzertifikat."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    def erzeuge(san, ab, bis):
        schluessel = ec.generate_private_key(ec.SECP256R1())
        inhaber = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "meldi")])
        herausgeber = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, aussteller)])
        bauer = (
            x509.CertificateBuilder().subject_name(inhaber).issuer_name(herausgeber)
            .public_key(schluessel.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(ab).not_valid_after(bis)
        )
        if san:
            bauer = bauer.add_extension(x509.SubjectAlternativeName([x509.DNSName(n) for n in san]), critical=False)
        return bauer.sign(schluessel, hashes.SHA256())

    pem = erzeuge(namen, JETZT - timedelta(days=ab_tage), JETZT + timedelta(days=tage)).public_bytes(
        serialization.Encoding.PEM
    )
    if kette:
        pem += erzeuge(["zwischen.beispiel.dedyn.io"], JETZT, JETZT + timedelta(days=900)).public_bytes(
            serialization.Encoding.PEM
        )
    crt = z.zertifikat_pfad(data_dir, z.Einstellungen((NAME,), TOKEN, server=server))
    crt.parent.mkdir(parents=True, exist_ok=True)
    crt.write_bytes(pem)
    return z.lies_zertifikat(crt)


class FakeCaddy:
    """Stellvertreter für Caddy: Protokoll der Aufrufe samt Umgebung, und er legt das Zertifikat in den Speicher.

    `art`: holt (Standard, legt es nach `verzoegerung` s ab, nur mit dem deSEC-Caddyfile), keins (läuft, holt nichts),
    stirbt (Absturz gleich nach dem Start)."""

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self._monkeypatch = monkeypatch
        self.skript = tmp_path / "fake_caddy.py"
        self.skript.write_text(FAKE_CADDY, encoding="utf-8")
        self.protokoll = tmp_path / "fake_caddy.jsonl"
        monkeypatch.setenv("FAKE_CADDY_PROTOKOLL", str(self.protokoll))
        for name in ("FAKE_CADDY", "FAKE_CADDY_ZERTIFIKAT", "FAKE_CADDY_VERZOEGERUNG"):
            monkeypatch.delenv(name, raising=False)
        monkeypatch.setattr(p, "caddy_kommando", lambda datei: [sys.executable, str(self.skript), str(datei)])
        # Der Server ist hier gleichgültig, er soll nur laufen.
        monkeypatch.setattr(p, "server_kommando", lambda proxy=None: [sys.executable, "-c", LAEUFT])
        monkeypatch.setattr(p, "meldi_host", lambda: "192.168.8.10")
        monkeypatch.setattr(z, "ZEITGRENZE_START", 2.0)

    def liefert(self, einstellungen: z.Einstellungen, verzoegerung: float = 0) -> None:
        self._monkeypatch.setenv("FAKE_CADDY_ZERTIFIKAT", str(z.zertifikat_pfad(self._data_dir, einstellungen)))
        self._monkeypatch.setenv("FAKE_CADDY_VERZOEGERUNG", str(verzoegerung))

    @property
    def art(self) -> str:
        return os.environ.get("FAKE_CADDY", "holt")

    @art.setter
    def art(self, wert: str) -> None:
        self._monkeypatch.setenv("FAKE_CADDY", wert)

    @property
    def aufrufe(self) -> list[dict]:
        if not self.protokoll.exists():
            return []
        return [json.loads(zeile) for zeile in self.protokoll.read_text(encoding="utf-8").splitlines()]


@pytest.fixture
def fake_caddy(tmp_path, monkeypatch):
    fake = FakeCaddy(tmp_path, monkeypatch)
    fake._data_dir = tmp_path
    return fake


@pytest.fixture
def kein_dns(monkeypatch):
    """Tests laufen ohne Netz: Jede Namensauflösung scheitert."""
    def fehler(_):
        raise OSError("kein DNS im Test")

    monkeypatch.setattr(z.socket, "gethostbyname_ex", fehler)


def _stand(data_dir: Path, _daten=None, **felder) -> z.Stand:
    """Stand wie im Betrieb. Das Zertifikat liest er selbst aus dem Speicher, `_daten` sagt nur, was dort liegt."""
    felder = {"einstellungen": z.Einstellungen((NAME,), TOKEN), "aktiv": True, "dns_ok": True} | felder
    return z.Stand(data_dir, data_dir / "logs", **felder)


def _dienste(tmp_path: Path, **kwargs) -> p.Dienste:
    return p.dienste_fuer(tmp_path, Startauftrag(KENNUNG, "Brand", tmp_path / "nas"), **kwargs)


def test_ohne_zertifikat_json_keine_einstellungen(tmp_path):
    assert z.lade_einstellungen(tmp_path) is None


@pytest.mark.parametrize("inhalt", [
    "kein json",
    f'{{"namen": ["{NAME}"], "desec_token": "{TOKEN}"',  # Klammer fehlt, Fehler direkt hinter dem Token
    "[]",
    json.dumps({"desec_token": TOKEN}),
    json.dumps({"namen": [], "desec_token": TOKEN}),
    json.dumps({"namen": NAME, "desec_token": TOKEN}),
    json.dumps({"namen": [42], "desec_token": TOKEN}),
    json.dumps({"namen": ["kein name"], "desec_token": TOKEN}),
    json.dumps({"namen": [TOKEN], "desec_token": TOKEN}),  # verwechselt
    json.dumps({"namen": ["-meldi.beispiel.dedyn.io"], "desec_token": TOKEN}),
    json.dumps({"namen": ["192.168.8.10"], "desec_token": TOKEN}),
    json.dumps({"namen": ["localhost"], "desec_token": TOKEN}),
    json.dumps({"namen": [NAME]}),
    json.dumps({"namen": [NAME], "desec_token": "  "}),
    json.dumps({"namen": [NAME], "desec_token": 4711}),
    json.dumps({"namen": [NAME], "desec_token": TOKEN, "email": "keine adresse"}),
    json.dumps({"namen": [NAME], "desec_token": TOKEN, "email": ["a@b.de"]}),
    json.dumps({"namen": [NAME], "desec_token": TOKEN, "server": "http://acme.beispiel.dedyn.io/"}),
    json.dumps({"namen": [NAME], "desec_token": TOKEN, "server": "zerossl"}),  # kein bekannter Kurzname
    *(json.dumps({"namen": [NAME], "desec_token": TOKEN, "server": server}) for server in [
        "https://x.beispiel.dedyn.io/{env.DESEC_TOKEN}",  # Caddy setzt Platzhalter in `dir` ein
        "https://x.beispiel.dedyn.io/{file./etc/passwd}",
        "https://x.beispiel.dedyn.io/a}b", "https://x.beispiel.dedyn.io/a\"b", "https://x.beispiel.dedyn.io/a b",
        "https://{env.X}.beispiel.dedyn.io/dir", "https://x.beispiel.dedyn.io:abc/dir",
        "https://x.beispiel.dedyn.io:0/dir", "https://x.beispiel.dedyn.io:70000/dir", "https://x.beispiel.dedyn.io:/dir",
        "https://x.beispiel.dedyn.io/dir?q=1", "https://x.beispiel.dedyn.io/dir#f", "https://user@x.beispiel.dedyn.io/dir",
        "https://user:pw@x.beispiel.dedyn.io/dir", "https:///dir", "https://x_y/dir",
    ]),
    json.dumps({"namen": [NAME], "desec_token": TOKEN, "email": "a@b.de\nadmin on"}),  # kommt als Text ins Caddyfile
    json.dumps({"namen": [NAME], "desec_token": TOKEN, "email": "a}@b.de"}),
])
def test_fehlerhafte_zertifikat_json(tmp_path, inhalt):
    (tmp_path / "zertifikat.json").write_text(inhalt, encoding="utf-8")
    with pytest.raises(z.EinstellungsFehler) as fehler:
        z.lade_einstellungen(tmp_path)
    assert TOKEN not in str(fehler.value) and str(fehler.value)


@pytest.mark.parametrize("server", [
    "https://acme.beispiel.dedyn.io/directory", "https://localhost:14000/dir", "https://10.0.0.5:9000/", "https://x.beispiel.dedyn.io",
])
def test_eigene_acme_adresse_wird_angenommen_und_hat_ein_ca_verzeichnis(tmp_path, server):
    _einstellungen(tmp_path, server=server)
    e = z.lade_einstellungen(tmp_path)
    assert e.acme_ca == server and z.zertifikat_pfad(tmp_path, e).is_relative_to(tmp_path / "caddy" / "certificates")


def test_zertifikat_json_nicht_utf8(tmp_path):
    (tmp_path / "zertifikat.json").write_bytes(b'{"namen": ["\xff"]}')
    with pytest.raises(z.EinstellungsFehler, match="UTF-8"):
        z.lade_einstellungen(tmp_path)


@pytest.mark.parametrize("daten, erwartet", [
    ({}, ((NAME,), None, None)),
    ({"namen": [f" {NAME.upper()} ", MOBIL, NAME]}, ((NAME, MOBIL), None, None)),
    ({"email": "elw@beispiel.dedyn.io", "server": "letsencrypt-staging"},
     ((NAME,), "elw@beispiel.dedyn.io", "letsencrypt-staging")),
    ({"email": "", "server": None}, ((NAME,), None, None)),
])
def test_gueltige_zertifikat_json(tmp_path, daten, erwartet):
    _einstellungen(tmp_path, **daten)
    e = z.lade_einstellungen(tmp_path)
    assert (e.namen, e.email, e.server) == erwartet
    assert e.desec_token == TOKEN and e.host == NAME


def test_zertifikat_json_mit_bom(tmp_path):
    (tmp_path / "zertifikat.json").write_bytes(
        b"\xef\xbb\xbf" + json.dumps({"namen": [NAME], "desec_token": TOKEN}).encode()
    )
    assert z.lade_einstellungen(tmp_path).namen == (NAME,)


def test_token_steht_nicht_in_repr():
    e = z.Einstellungen((NAME,), TOKEN, "elw@beispiel.dedyn.io")
    assert TOKEN not in repr(e) and TOKEN not in str(e)
    assert TOKEN not in repr(z.Stand(Path("d"), Path("l"), einstellungen=e))


@pytest.mark.parametrize("server, staging", [
    (None, False), ("letsencrypt", False), ("letsencrypt-staging", True), (STAGING_URL, True),
])
def test_staging_server_erkennen(server, staging):
    assert z.Einstellungen((NAME,), TOKEN, server=server).staging is staging


@pytest.mark.parametrize("url, ordner", [
    (z.ACME_PRODUKTION, "acme-v02.api.letsencrypt.org-directory"),
    (STAGING_URL, "acme-staging-v02.api.letsencrypt.org-directory"),
    ("https://localhost:14000/dir", "localhost-14000-dir"),
    ("https://acme.beispiel.dedyn.io/a/b/", "acme.beispiel.dedyn.io-a-b"),
])
def test_ca_verzeichnis_wie_in_caddys_speicher(url, ordner):
    """Die Ableitung ist von `ACMEIssuer.issuerKey` in certmagic abgeschrieben. Die beiden Let's-Encrypt-Namen sind die,
    unter denen Caddy tatsächlich ablegt."""
    assert z.ca_verzeichnis(url) == ordner


@pytest.mark.parametrize("server, ca", [
    (None, z.ACME_PRODUKTION), ("letsencrypt", z.ACME_PRODUKTION), ("letsencrypt-staging", STAGING_URL),
    ("https://acme.beispiel.dedyn.io/dir", "https://acme.beispiel.dedyn.io/dir"),
])
def test_acme_server_aus_der_einstellung(server, ca):
    assert z.Einstellungen((NAME,), TOKEN, server=server).acme_ca == ca


def test_zertifikat_liegt_im_speicher_von_caddy(tmp_path):
    echt = z.zertifikat_pfad(tmp_path, z.Einstellungen((NAME,), TOKEN))
    test = z.zertifikat_pfad(tmp_path, z.Einstellungen((NAME,), TOKEN, server="letsencrypt-staging"))
    assert echt == tmp_path / "caddy" / "certificates" / "acme-v02.api.letsencrypt.org-directory" / NAME / f"{NAME}.crt"
    assert test.parent.parent.name == "acme-staging-v02.api.letsencrypt.org-directory" and test != echt
    assert z.zertifikat_pfad(tmp_path, z.Einstellungen((NAME.upper(),), TOKEN)).name == f"{NAME}.crt"


def test_token_nur_in_der_umgebung_von_caddy(tmp_path):
    basis = {"PATH": "x", "DESEC_TOKEN": "alt", "MELDI_STARTER_TOKEN": "s", "MELDI_EMAIL_OPTION": "email boese@x.de"}
    server = p.server_umgebung(tmp_path, Startauftrag(KENNUNG, "Brand", tmp_path), basis)
    assert "DESEC_TOKEN" not in server and TOKEN not in server.values()
    lokal = p.caddy_umgebung("192.168.8.10", tmp_path, None, basis)
    assert "DESEC_TOKEN" not in lokal and "MELDI_STARTER_TOKEN" not in lokal
    desec = p.caddy_umgebung(NAME, tmp_path, _stand(tmp_path), basis)
    assert desec["DESEC_TOKEN"] == TOKEN and "MELDI_STARTER_TOKEN" not in desec
    assert desec["MELDI_EMAIL_OPTION"] == ""  # kein Rest aus der Umgebung des Startfensters


@pytest.mark.parametrize("einstellungen, ca, email", [
    (z.Einstellungen((NAME,), TOKEN), z.ACME_PRODUKTION, ""),
    (z.Einstellungen((NAME, MOBIL), TOKEN, "elw@beispiel.dedyn.io", "letsencrypt-staging"), STAGING_URL,
     "email elw@beispiel.dedyn.io"),
])
def test_caddy_umgebung_im_zertifikat_betrieb(tmp_path, einstellungen, ca, email):
    u = p.caddy_umgebung(einstellungen.host, tmp_path, _stand(tmp_path, einstellungen=einstellungen), {})
    assert u == {
        "MELDI_HOST": NAME, "MELDI_HOSTS": " ".join(einstellungen.namen), "MELDI_CADDY_DIR": (tmp_path / "caddy").as_posix(),
        "MELDI_ACME_CA": ca, "MELDI_EMAIL_OPTION": email, "DESEC_TOKEN": TOKEN,
    }
    assert "\\" not in u["MELDI_CADDY_DIR"]
    assert p.caddy_umgebung("192.168.8.10", tmp_path, None, {"MELDI_TLS_CERT": "alt"}) == {
        "MELDI_TLS_CERT": "alt", "MELDI_HOST": "192.168.8.10", "MELDI_CADDY_DIR": (tmp_path / "caddy").as_posix()
    }


def _caddy_mit_desec_modul() -> str | None:
    programm = p.caddy_programm()
    if programm is None:
        return None
    module = subprocess.run([programm, "list-modules"], capture_output=True, text=True)
    return programm if module.returncode == 0 and "dns.providers.desec" in module.stdout.split() else None


@pytest.mark.skipif(_caddy_mit_desec_modul() is None, reason="Caddy mit deSEC-Modul nicht gebaut")
def test_caddyfile_desec_ist_mit_der_startfenster_umgebung_gueltig(tmp_path):
    """Umgebung wie im Startfenster. Ein Tippfehler im Caddyfile oder in den Variablen fiele sonst erst beim ersten
    echten deSEC-Start auf. Dieselbe Prüfung läuft im CI-Job `Caddy-Build` ohne Überspringen."""
    stand = _stand(tmp_path, einstellungen=z.Einstellungen((NAME, MOBIL), TOKEN, "elw@beispiel.dedyn.io"))
    umgebung = p.caddy_umgebung(NAME, tmp_path, stand, dict(os.environ))
    kommando = [_caddy_mit_desec_modul(), "validate", "--adapter", "caddyfile", "--config", str(p.CADDYFILE_DESEC)]
    ok = subprocess.run(kommando, env=umgebung, capture_output=True, text=True)
    assert ok.returncode == 0, ok.stderr
    ohne_email = p.caddy_umgebung(NAME, tmp_path, _stand(tmp_path), dict(os.environ))
    assert subprocess.run(kommando, env=ohne_email, capture_output=True).returncode == 0
    leer = {k: v for k, v in os.environ.items() if not k.startswith(("MELDI_", "DESEC_"))}
    assert subprocess.run(kommando, env=leer, capture_output=True).returncode != 0  # die Prüfung ist nicht leer


@pytest.mark.skipif(_caddy_mit_desec_modul() is None, reason="Caddy mit deSEC-Modul nicht gebaut")
def test_token_steht_nach_dem_einlesen_nicht_in_der_konfiguration(tmp_path):
    """Das Modul ersetzt `{env.DESEC_TOKEN}` erst in `Provision` (caddy-dns/desec, module.go). Beim Einlesen des
    Caddyfiles darf der Token noch nicht im Klartext in der JSON-Konfiguration stehen."""
    stand = _stand(tmp_path, einstellungen=z.Einstellungen((NAME, MOBIL), TOKEN, "elw@beispiel.dedyn.io"))
    umgebung = p.caddy_umgebung(NAME, tmp_path, stand, dict(os.environ))
    ergebnis = subprocess.run(
        [_caddy_mit_desec_modul(), "adapt", "--adapter", "caddyfile", "--config", str(p.CADDYFILE_DESEC)],
        env=umgebung, capture_output=True, text=True,
    )
    assert ergebnis.returncode == 0, ergebnis.stderr
    assert TOKEN not in ergebnis.stdout and "{env.DESEC_TOKEN}" in ergebnis.stdout
    assert STAGING_URL not in ergebnis.stdout and z.ACME_PRODUKTION in ergebnis.stdout
    config = json.loads(ergebnis.stdout)
    (regel,) = config["apps"]["tls"]["automation"]["policies"]
    assert regel["subjects"] == [NAME, MOBIL]  # alle Namen aus zertifikat.json, nicht nur der erste
    assert regel["issuers"][0]["email"] == "elw@beispiel.dedyn.io" and config["admin"]["disabled"] is True


def test_lies_zertifikat(tmp_path):
    daten = _zertifikat(tmp_path, namen=(NAME, MOBIL), tage=60, kette=True)
    pfad = z.zertifikat_pfad(tmp_path, z.Einstellungen((NAME,), TOKEN))
    assert daten.namen == {NAME, MOBIL} and not daten.staging
    assert daten.gueltig_bis.tzinfo is not None
    assert abs(daten.gueltig_bis - (JETZT + timedelta(days=60))) < timedelta(seconds=1)
    assert z.gueltig_bis(pfad) == daten.gueltig_bis
    kaputt = tmp_path / "kaputt.crt"
    kaputt.write_text("kein Zertifikat", encoding="utf-8")
    assert z.lies_zertifikat(kaputt) is None and z.lies_zertifikat(tmp_path / "fehlt.crt") is None
    assert _zertifikat(tmp_path, aussteller=STAGING_AUSSTELLER).staging


def test_stand_liest_den_speicher_von_caddy_immer_neu(tmp_path):
    stand = _stand(tmp_path)
    assert stand.zertifikat is None
    erstes = _zertifikat(tmp_path, tage=60)
    assert stand.zertifikat == erstes
    zweites = _zertifikat(tmp_path, tage=89, kette=True)  # erneuert: andere Datei
    assert stand.zertifikat == zweites and zweites != erstes
    z.zertifikat_pfad(tmp_path, stand.einstellungen).unlink()
    assert stand.zertifikat is None


def test_stand_merkt_sich_kein_unlesbares_zertifikat(tmp_path, monkeypatch):
    """Windows sperrt die Datei kurz, wenn Caddy sie schreibt. Das Ergebnis „unlesbar“ darf nicht für denselben
    Dateistand (mtime, Größe) hängen bleiben."""
    stand = _stand(tmp_path)
    daten = _zertifikat(tmp_path, tage=60)
    echt = z.lies_zertifikat
    monkeypatch.setattr(z, "lies_zertifikat", lambda pfad: None)  # gesperrt
    assert stand.zertifikat is None
    monkeypatch.setattr(z, "lies_zertifikat", echt)  # Datei unverändert, jetzt lesbar
    assert stand.zertifikat == daten


@pytest.mark.parametrize("zertifikat, namen, server, brauchbar", [
    (None, (NAME,), None, False),
    ({"tage": -1}, (NAME,), None, False),  # abgelaufen
    ({"namen": (MOBIL,)}, (NAME,), None, False),  # gilt nicht für den WLAN-Namen
    ({"namen": ()}, (NAME,), None, False),  # ohne SAN
    ({"tage": 89}, (NAME,), None, True),  # frisch
    ({"tage": 5}, (NAME,), None, True),  # bald ablaufend: Caddy erneuert selbst, das Zertifikat taugt noch
    ({"namen": (NAME, MOBIL)}, (NAME,), None, True),  # weitere Namen im Zertifikat stören nicht
    ({"aussteller": STAGING_AUSSTELLER}, (NAME,), None, False),  # Staging, aber echter Server verlangt
    ({"aussteller": STAGING_AUSSTELLER}, (NAME,), "letsencrypt", False),
    ({"aussteller": STAGING_AUSSTELLER}, (NAME,), "letsencrypt-staging", True),  # zum Ausprobieren
    ({"aussteller": STAGING_AUSSTELLER}, (NAME,), STAGING_URL, True),
    ({}, (NAME,), "letsencrypt-staging", True),  # echtes Zertifikat taugt immer
])
def test_entscheidung(tmp_path, zertifikat, namen, server, brauchbar):
    daten = _zertifikat(tmp_path, server=server, **zertifikat) if zertifikat is not None else None
    lage = z.lage(z.Einstellungen(namen, TOKEN, server=server), daten, JETZT)
    assert lage.brauchbar is brauchbar
    assert (lage.ursache is None) == brauchbar


# --- Ablauf beim Start ---


def test_start_mit_brauchbarem_zertifikat_startet_caddy_gleich_mit_desec(tmp_path, fake_caddy, kein_dns):
    _einstellungen(tmp_path, namen=[NAME, MOBIL], email="elw@beispiel.dedyn.io")
    _zertifikat(tmp_path, tage=60)
    gemeldet: list[str] = []
    d = _dienste(tmp_path, melde=gemeldet.append)
    assert d.zertifikat.aktiv and d.rueckfall is None and d.host == NAME
    d.starten()
    try:
        _warte_bis(lambda: len(fake_caddy.aufrufe) == 1)
        (aufruf,) = fake_caddy.aufrufe
        assert aufruf["datei"] == str(p.CADDYFILE_DESEC) and gemeldet == []  # nichts zu warten
        assert aufruf["env"] | {} == {
            "DESEC_TOKEN": TOKEN, "MELDI_ACME_CA": z.ACME_PRODUKTION, "MELDI_HOST": NAME, "MELDI_HOSTS": f"{NAME} {MOBIL}",
            "MELDI_CADDY_DIR": (tmp_path / "caddy").as_posix(), "MELDI_EMAIL_OPTION": "email elw@beispiel.dedyn.io",
        }
        assert d.server.laeuft and d.caddy.laeuft and d.adresse == f"https://{NAME}/" and d.ca_root is None
        assert d.server.befehl.umgebung["MELDI_ADRESSE"] == f"https://{NAME}"
    finally:
        d.stoppen(5)


def test_staging_wird_aus_dem_staging_ordner_gelesen(tmp_path, fake_caddy, kein_dns):
    _einstellungen(tmp_path, server="letsencrypt-staging")
    _zertifikat(tmp_path, tage=60, aussteller=STAGING_AUSSTELLER, server="letsencrypt-staging")
    d = _dienste(tmp_path)
    assert d.zertifikat.aktiv and d.rueckfall is None
    assert d.caddy.befehl.umgebung["MELDI_ACME_CA"] == STAGING_URL
    texte = [(m.stufe, m.text) for m in d.zertifikat.anzeige().meldungen]
    assert (z.Stufe.WARNUNG, "Test-Zertifikat (Staging): Handys vertrauen ihm nicht.") in texte


def test_staging_zertifikat_zaehlt_bei_echtem_server_nicht(tmp_path, fake_caddy, kein_dns):
    """Es liegt im Ordner der Staging-CA, den der echte Server nie ansieht: Caddy holt ein echtes."""
    _einstellungen(tmp_path)
    _zertifikat(tmp_path, tage=60, aussteller=STAGING_AUSSTELLER, server="letsencrypt-staging")
    d = _dienste(tmp_path)
    assert not d.zertifikat.aktiv and d.rueckfall is not None and d.zertifikat.zertifikat is None


@pytest.mark.parametrize("vorher", [
    None,
    {"namen": ("anders.beispiel.dedyn.io",)},
    {"aussteller": STAGING_AUSSTELLER},
    {"tage": -1},
])
def test_ohne_brauchbares_zertifikat_holt_caddy_es_waehrend_des_startens(tmp_path, fake_caddy, kein_dns, vorher):
    _einstellungen(tmp_path)
    einstellungen = z.lade_einstellungen(tmp_path)
    if vorher is not None:
        _zertifikat(tmp_path, **vorher)
    fake_caddy.liefert(einstellungen, verzoegerung=0.5)
    gemeldet: list[str] = []
    d = _dienste(tmp_path, melde=gemeldet.append)
    assert not d.zertifikat.aktiv and d.rueckfall is not None and d.host == NAME
    assert d.caddy.befehl.kommando[-1] == str(p.CADDYFILE_DESEC) and not d.server.laeuft
    d.starten()
    try:
        assert gemeldet == ["Zertifikat wird geholt..."]
        assert d.zertifikat.aktiv and d.zertifikat.rueckfall is None and d.zertifikat.dns_ok is False
        assert d.server.laeuft and d.caddy.laeuft and d.host == NAME and d.ca_root is None
        assert [a["datei"] for a in fake_caddy.aufrufe] == [str(p.CADDYFILE_DESEC)]  # kein Rückfall
        assert d.server.befehl.umgebung["MELDI_ADRESSE"] == f"https://{NAME}"
        assert d.zertifikat.anzeige().zeile.startswith("gültig bis ")
    finally:
        d.stoppen(5)


def test_ohne_zertifikat_faellt_es_nach_der_zeitgrenze_auf_die_lokale_ca_zurueck(tmp_path, fake_caddy, kein_dns):
    _einstellungen(tmp_path)
    fake_caddy.art = "keins"
    d = _dienste(tmp_path)
    beginn = time.monotonic()
    d.starten()
    try:
        assert 1.5 < time.monotonic() - beginn < 20  # ZEITGRENZE_START ist im Test 2 s
        _warte_bis(lambda: len(fake_caddy.aufrufe) == 2)
        assert [a["datei"] for a in fake_caddy.aufrufe] == [str(p.CADDYFILE_DESEC), str(p.CADDYFILE)]
        lokal = fake_caddy.aufrufe[1]["env"]
        assert lokal["MELDI_HOST"] == "192.168.8.10" and lokal["DESEC_TOKEN"] is None
        assert d.server.laeuft and d.caddy.laeuft and not d.abgestuerzt and not d.zertifikat.aktiv
        assert d.host == "192.168.8.10" and d.adresse == "https://192.168.8.10/"
        assert d.ca_root == tmp_path / "caddy" / "pki" / "authorities" / "local" / "root.crt"
        assert d.server.befehl.umgebung["MELDI_ADRESSE"] == "https://192.168.8.10"
        assert d.server.befehl.umgebung["MELDI_CA_ROOT"] == str(d.ca_root)
        anzeige = d.zertifikat.anzeige()
        assert anzeige.zeile == "keins, lokale Zertifizierungsstelle"
        ((stufe, text),) = [(m.stufe, m.text) for m in anzeige.meldungen]
        assert stufe == z.Stufe.FEHLER
        assert text.startswith("Kein Zertifikat: Handys ohne installiertes Zertifikat kommen nicht hinein (keine Antwort nach 2 s")
        assert str(tmp_path / "logs" / "caddy.log") in text  # Verweis auf das Log von Caddy
        for umgebung in (d.server.befehl.umgebung, lokal):
            assert TOKEN not in umgebung.values()
    finally:
        d.stoppen(5)


def test_ohne_zertifikat_starten_bricht_das_warten_ab(tmp_path, monkeypatch, fake_caddy, kein_dns):
    monkeypatch.setattr(z, "ZEITGRENZE_START", 30.0)
    _einstellungen(tmp_path)
    fake_caddy.art = "keins"
    abbruch = threading.Event()
    d = _dienste(tmp_path, abbruch=abbruch)
    # „Ohne Zertifikat starten“, sobald Caddy gestartet ist
    knopf = threading.Thread(target=lambda: (_warte_bis(lambda: len(fake_caddy.aufrufe) == 1), abbruch.set()))
    knopf.start()
    beginn = time.monotonic()
    d.starten()
    knopf.join(5)
    try:
        assert time.monotonic() - beginn < 20  # nicht die ganze Zeitgrenze von 30 s
        assert d.zertifikat.rueckfall == "abgebrochen" and not d.zertifikat.aktiv
        _warte_bis(lambda: len(fake_caddy.aufrufe) == 2)
        assert [a["datei"] for a in fake_caddy.aufrufe] == [str(p.CADDYFILE_DESEC), str(p.CADDYFILE)]
        assert d.server.laeuft and d.caddy.laeuft
    finally:
        d.stoppen(5)


def test_zertifikat_waehrend_des_wartens_ist_kein_rueckfall(tmp_path, fake_caddy, kein_dns):
    _einstellungen(tmp_path)
    fake_caddy.liefert(z.lade_einstellungen(tmp_path), verzoegerung=1.0)
    d = _dienste(tmp_path)
    d.starten()
    try:
        assert d.zertifikat.aktiv and d.host == NAME
        assert [a["datei"] for a in fake_caddy.aufrufe] == [str(p.CADDYFILE_DESEC)]
    finally:
        d.stoppen(5)


def test_schliessen_waehrend_des_wartens_startet_nichts_mehr(tmp_path, monkeypatch, fake_caddy, kein_dns):
    """Das Schließen setzt auch den Abbruch, soll aber keinen Rückfall starten, der gleich hart gestoppt würde."""
    monkeypatch.setattr(z, "ZEITGRENZE_START", 30.0)
    _einstellungen(tmp_path)
    fake_caddy.art = "keins"
    abbruch, schliessen = threading.Event(), threading.Event()
    d = _dienste(tmp_path, abbruch=abbruch, schliessen=schliessen)

    def fenster_schliessen():
        _warte_bis(lambda: len(fake_caddy.aufrufe) == 1)
        schliessen.set()
        abbruch.set()

    faden = threading.Thread(target=fenster_schliessen)
    faden.start()
    d.starten()
    faden.join(5)
    try:
        assert not d.server.laeuft and d.server._prozess is None  # weder Server noch lokaler Caddy
        assert [a["datei"] for a in fake_caddy.aufrufe] == [str(p.CADDYFILE_DESEC)]
        assert d.zertifikat.rueckfall is None and d.host == NAME
    finally:
        d.stoppen(5)
    assert not d.caddy.laeuft


def test_zertifikat_da_aber_fenster_geschlossen_startet_den_server_nicht(tmp_path, fake_caddy, kein_dns):
    _einstellungen(tmp_path)
    fake_caddy.liefert(z.lade_einstellungen(tmp_path), verzoegerung=0.3)
    schliessen = threading.Event()
    schliessen.set()
    d = _dienste(tmp_path, schliessen=schliessen)
    d.starten()
    try:
        assert d.server._prozess is None
    finally:
        d.stoppen(5)


def test_deSEC_ohne_caddy_nimmt_nicht_den_desec_namen_als_host(tmp_path, monkeypatch, fake_caddy):
    """Ohne Caddy (für die deSEC-Datei) gäbe es https://<deSEC-Name> in den QR-Links, aber kein Zertifikat und kein Root."""
    _einstellungen(tmp_path)
    original = p.caddy_kommando
    monkeypatch.setattr(p, "caddy_kommando", lambda datei: None if datei == p.CADDYFILE_DESEC else original(datei))
    d = _dienste(tmp_path, verbindung=Verbindung.DESEC)
    assert d.caddy is None and d.host == "192.168.8.10" and d.rueckfall is None
    assert d.ca_root == v.ca_root(tmp_path)
    assert d.server.befehl.umgebung["MELDI_ADRESSE"] == "http://localhost:8000"


def test_caddy_stirbt_beim_warten_dann_gleich_der_rueckfall(tmp_path, monkeypatch, fake_caddy, kein_dns):
    monkeypatch.setattr(z, "ZEITGRENZE_START", 30.0)
    _einstellungen(tmp_path)
    fake_caddy.art = "stirbt"
    d = _dienste(tmp_path)
    beginn = time.monotonic()
    d.starten()
    try:
        assert time.monotonic() - beginn < 20  # er wartet nicht auf eine Zeitgrenze, die nichts mehr bringt
        assert d.zertifikat.rueckfall == "Caddy läuft nicht mehr" and d.server.laeuft
        _warte_bis(lambda: len(fake_caddy.aufrufe) == 2)  # danach läuft der lokale Caddy
        assert [a["datei"] for a in fake_caddy.aufrufe] == [str(p.CADDYFILE_DESEC), str(p.CADDYFILE)]
    finally:
        d.stoppen(5)


def test_stoppen_nach_dem_rueckfall_beendet_alles(tmp_path, fake_caddy, kein_dns):
    _einstellungen(tmp_path)
    fake_caddy.art = "keins"
    d = _dienste(tmp_path)
    d.starten()
    d.stoppen(5)
    assert not d.caddy.laeuft and not d.server.laeuft
    d.neu_starten()
    d.caddy_neu_starten()
    assert not d.caddy.laeuft and not d.server.laeuft


def test_caddy_wechsel_zaehlt_nicht_als_absturz(tmp_path):
    d = p.Dienste(_befehl(tmp_path, LAEUFT), _befehl(tmp_path, LAEUFT, name="caddy"), tmp_path / "logs", NAME)
    d.starten()
    try:
        d.caddy.stoppe(5)
        assert d.abgestuerzt and not d.caddy_laeuft
        d._caddy_wechsel = True
        assert not d.abgestuerzt and d.caddy_laeuft and d.adresse == f"https://{NAME}/"
        d._caddy_wechsel = False
    finally:
        d.stoppen(5)
    d.caddy_neu_starten()  # nach dem Beenden kein neuer Caddy
    d.neu_starten()
    assert not d.caddy.laeuft and not d.server.laeuft


# --- Anzeige ---


@pytest.mark.parametrize("lage, zeile, stufen", [
    ({"tage": 60}, "gültig bis ", []),  # brauchbar: normal
    ({"tage": 60, "aussteller": STAGING_AUSSTELLER, "server": "letsencrypt-staging"}, "gültig bis ", ["warnung"]),
    ({"tage": 14}, "gültig bis ", ["warnung"]),  # 13,99 Tage: Erneuerung klappt nicht
    ({"tage": 20}, "gültig bis ", []),
    ({"tage": -1, "ab_tage": 100}, "abgelaufen am ", ["fehler"]),
    (None, "Zertifikat wird geholt...", []),  # noch keines
])
def test_anzeige_aus_dem_speicher_nach_der_tabelle(tmp_path, lage, zeile, stufen):
    einstellungen = z.Einstellungen((NAME,), TOKEN, server=(lage or {}).get("server"))
    if lage is not None:
        _zertifikat(tmp_path, **lage)
    stand = _stand(tmp_path, einstellungen=einstellungen)
    anzeige = stand.anzeige(JETZT + timedelta(minutes=1))
    assert anzeige.zeile.startswith(zeile)
    assert [m.stufe.value for m in anzeige.meldungen] == stufen


def test_zertifikat_laeuft_im_betrieb_ab(tmp_path):
    daten = _zertifikat(tmp_path, tage=20)
    stand = _stand(tmp_path, daten)
    assert stand.anzeige(JETZT).meldungen == ()
    bald = stand.anzeige(daten.gueltig_bis - timedelta(days=10))
    assert bald.zeile.startswith("gültig bis ")
    assert [m.stufe for m in bald.meldungen] == [z.Stufe.WARNUNG] and "läuft am" in bald.meldungen[0].text
    abgelaufen = stand.anzeige(daten.gueltig_bis + timedelta(hours=1))
    assert abgelaufen.zeile.startswith("abgelaufen am ")
    assert [m.stufe for m in abgelaufen.meldungen] == [z.Stufe.FEHLER]


# --- Dienste ---


def test_dienste_im_zertifikat_betrieb(tmp_path, monkeypatch, fake_caddy, kein_dns):
    _einstellungen(tmp_path, namen=[NAME, MOBIL])
    _zertifikat(tmp_path, namen=(NAME, MOBIL), tage=60)
    monkeypatch.setenv("MELDI_HOST", "192.168.8.10")  # das Zertifikat gilt nur für seine Namen
    monkeypatch.setenv("DESEC_TOKEN", "alt")
    d = _dienste(tmp_path)
    assert d.host == NAME and d.zertifikat.aktiv and d.rueckfall is None
    assert d.server.befehl.umgebung["MELDI_ADRESSE"] == f"https://{NAME}"
    assert d.caddy.befehl.kommando[-1] == str(p.CADDYFILE_DESEC)
    caddy = d.caddy.befehl.umgebung
    assert caddy["MELDI_HOST"] == NAME and caddy["DESEC_TOKEN"] == TOKEN  # nicht der alte aus der Umgebung
    assert "DESEC_TOKEN" not in d.server.befehl.umgebung and TOKEN not in d.server.befehl.umgebung.values()
    assert not any(TOKEN in teil for teil in d.caddy.befehl.kommando)  # nie auf der Kommandozeile


def test_dienste_mit_fehlerhafter_zertifikat_json_starten_lokal(tmp_path, monkeypatch, fake_caddy):
    """deSEC ist dann nicht wählbar (siehe test_verbindung), der Start geht mit der lokalen CA weiter."""
    (tmp_path / "zertifikat.json").write_text(json.dumps({"namen": [NAME], "desec_token": ""}), encoding="utf-8")
    d = _dienste(tmp_path)
    assert fake_caddy.aufrufe == [] and d.host == "192.168.8.10" and d.zertifikat is None
    assert d.caddy.befehl.kommando[-1] == str(p.CADDYFILE) and "DESEC_TOKEN" not in d.caddy.befehl.umgebung


def test_dienste_ohne_zertifikat_json_wie_bisher(tmp_path, fake_caddy):
    d = _dienste(tmp_path)
    assert d.zertifikat is None and d.host == "192.168.8.10" and d.rueckfall is None
    assert d.caddy.befehl.kommando[-1] == str(p.CADDYFILE)
    assert "DESEC_TOKEN" not in d.caddy.befehl.umgebung and "MELDI_ACME_CA" not in d.caddy.befehl.umgebung


def test_caddy_kommando_nennt_den_adapter(monkeypatch):
    monkeypatch.setattr(p.shutil, "which", lambda _: "/usr/bin/caddy")
    monkeypatch.setattr(p, "PROJECT_DIR", Path("/gibtsnicht"))
    assert p.caddy_kommando(p.CADDYFILE_DESEC) == [
        "/usr/bin/caddy", "run", "--adapter", "caddyfile", "--config", str(p.CADDYFILE_DESEC)
    ]

@pytest.mark.parametrize("datei, fremd", [("caddy.exe", "caddy"), ("caddy", "caddy.exe")])
def test_gebauter_caddy_hat_vorrang_vor_dem_im_path(monkeypatch, tmp_path, datei, fremd):
    """`tools/caddy_bauen.py` legt unter Windows `caddy.exe`, sonst `caddy` nach deploy/bin. Die Datei der anderen
    Plattform zählt nicht."""
    (tmp_path / "deploy" / "bin").mkdir(parents=True)
    gebaut = tmp_path / "deploy" / "bin" / datei
    gebaut.write_bytes(b"")
    (tmp_path / "deploy" / "bin" / fremd).write_bytes(b"")
    monkeypatch.setattr(p, "CADDY_DATEI", datei)
    monkeypatch.setattr(p.shutil, "which", lambda _: "/usr/bin/caddy")
    monkeypatch.setattr(p, "PROJECT_DIR", tmp_path)
    assert p.caddy_kommando(p.CADDYFILE)[0] == str(gebaut)


def test_ohne_gebauten_caddy_und_ohne_path_gibt_es_keinen(monkeypatch, tmp_path):
    monkeypatch.setattr(p.shutil, "which", lambda _: None)
    monkeypatch.setattr(p, "PROJECT_DIR", tmp_path)
    assert p.caddy_kommando(p.CADDYFILE) is None and p.caddy_programm() is None




# --- DNS ---


@pytest.mark.parametrize("adressen, erwartet", [
    (["192.168.8.10"], True),  # eigene WLAN-Adresse
    (["127.0.0.1"], True),  # hosts-Eintrag am ELW-Rechner
    (["192.168.9.99"], False),
    (None, False),  # löst nicht auf
])
def test_dns_pruefung(adressen, erwartet):
    def resolver(name):
        if name != NAME:  # der eigene Rechnername
            return ("elw", [], ["192.168.8.10", "10.0.0.5"])
        if adressen is None:
            raise OSError("NXDOMAIN")
        return (name, [], adressen)

    assert z.dns_zeigt_hierher(NAME, resolver) is erwartet


def test_dns_pruefung_haengt_nicht(tmp_path):
    los = threading.Event()

    def haengt(_):
        los.wait(10)
        raise OSError("offline")

    try:
        beginn = time.monotonic()
        assert z.dns_zeigt_hierher(NAME, haengt, zeitgrenze=0.1) is False
        _einstellungen(tmp_path)
        _zertifikat(tmp_path, tage=60)
        stand = z.beim_start(tmp_path, tmp_path / "logs", resolver=haengt, dns_zeitgrenze=0.1)
        assert time.monotonic() - beginn < 5
        assert stand.aktiv and stand.dns_ok is False
    finally:
        los.set()


@pytest.mark.parametrize("ab_tage, hinweis", [(100, False), (121, True)])
def test_desec_hinweis_nach_vier_monaten(tmp_path, ab_tage, hinweis):
    stand = _stand(tmp_path, _zertifikat(tmp_path, ab_tage=ab_tage, tage=20))
    texte = [m.text for m in stand.anzeige(JETZT).meldungen if m.stufe == z.Stufe.WARNUNG]
    assert any("deSEC" in t for t in texte) is hinweis


def test_caddyfiles_teilen_den_gemeinsamen_teil():
    def gemeinsam(datei: str) -> list[str]:
        zeilen = [zeile.strip() for zeile in (PROJECT_DIR / "deploy" / datei).read_text(encoding="utf-8").splitlines()]
        start = zeilen.index("encode gzip")
        return zeilen[start:zeilen.index("reverse_proxy 127.0.0.1:8000", start) + 1]

    assert gemeinsam("Caddyfile") == gemeinsam("Caddyfile.desec")
    text = (PROJECT_DIR / "deploy" / "Caddyfile.desec").read_text(encoding="utf-8")
    assert "dns desec" in text and "default_sni {$MELDI_HOST}" in text and "https://{$MELDI_HOSTS}" in text
    assert not (PROJECT_DIR / "deploy" / "Caddyfile.zertifikat").exists()


def _ohne_kommentare(datei: str) -> str:
    zeilen = (PROJECT_DIR / "deploy" / datei).read_text(encoding="utf-8").splitlines()
    return "\n".join(z.strip() for z in zeilen if not z.strip().startswith("#"))


@pytest.mark.parametrize("datei", ["Caddyfile", "Caddyfile.desec", "beispiele/Caddyfile.desec-eigen"])
def test_caddyfiles_schalten_die_admin_schnittstelle_ab(datei):
    assert re.search(r"^admin off$", _ohne_kommentare(datei), re.MULTILINE)


@pytest.mark.parametrize("datei", ["Caddyfile.desec", "beispiele/Caddyfile.desec-eigen"])
def test_token_steht_im_caddyfile_nur_als_env_platzhalter(datei):
    """`{$…}` setzt Caddy schon beim Einlesen ein, der Token stünde dann in der Konfiguration (auch im Kommentar)."""
    text = (PROJECT_DIR / "deploy" / datei).read_text(encoding="utf-8")
    assert "token {env.DESEC_TOKEN}" in text
    assert "{$DESEC_TOKEN" not in text and "$DESEC_TOKEN" not in text.replace("{env.DESEC_TOKEN}", "")


def test_nichts_ruft_die_admin_schnittstelle_von_caddy():
    """`admin off` ist nur sicher, wenn nichts `caddy stop`, `caddy reload` oder localhost:2019 braucht."""
    for pfad in [*(PROJECT_DIR / "backend" / "app").rglob("*.py"), *(PROJECT_DIR / "deploy").glob("*.ps1"),
                 *(PROJECT_DIR / "deploy").glob("*.sh"), PROJECT_DIR / "tools" / "paket.py"]:
        text = pfad.read_text(encoding="utf-8")
        assert not re.search(r"caddy\s+(stop|reload)|:2019", text, re.IGNORECASE), pfad


# --- Startfenster ---


def _fenster(tmp_path):
    tk = pytest.importorskip("tkinter")
    ctk = pytest.importorskip("customtkinter")

    from app.starter import farben
    from app.starter.fenster import Fenster

    farben.anwenden()
    try:
        root = ctk.CTk()
    except tk.TclError:
        pytest.skip("kein Display")
    root.withdraw()
    return root, Fenster(root, tmp_path), ctk


def test_betriebsansicht_zeigt_zertifikat_und_gelbe_hinweise(tmp_path):
    root, ansicht, ctk = _fenster(tmp_path)
    try:
        ansicht.auftrag = Startauftrag(KENNUNG, "Brand", tmp_path / "ablage")
        stand = _stand(tmp_path, _zertifikat(tmp_path, tage=60), dns_ok=False)
        ansicht.dienste = SimpleNamespace(
            server=SimpleNamespace(laeuft=True, exitcode=None, logdatei="server.log"),
            caddy=SimpleNamespace(laeuft=False, exitcode=None, logdatei="caddy.log"),
            caddy_laeuft=True,  # Wechsel auf die lokale CA: kein Absturz
            caddy_fehler=None, abgestuerzt=False, adresse=f"https://{NAME}/", host=NAME, token="t", zertifikat=stand,
            verbindung=Verbindung.DESEC, ca_root=None, proxy=None,
        )
        ansicht.zeige_betrieb()
        ansicht._wird_beendet = True
        felder = [k.get() for k in ansicht.rahmen.winfo_children() if isinstance(k, ctk.CTkEntry)]
        assert felder[-1].startswith("gültig bis ") and felder[-2] == "läuft, deSEC"
        assert ansicht.hinweis.cget("text") == f"DNS-Eintrag zeigt nicht auf diesen Rechner ({NAME})."
        assert ansicht.hinweis.winfo_manager() == "grid" and ansicht.warnung.cget("text") == ""
        stand.dns_ok = True
        ansicht._aktualisiere()
        assert ansicht.hinweis.winfo_manager() == ""
    finally:
        root.destroy()


def test_betriebsansicht_zeigt_ladefehler_des_modells(tmp_path):
    root, ansicht, _ = _fenster(tmp_path)
    try:
        ansicht.auftrag = Startauftrag(KENNUNG, "Brand", tmp_path / "ablage")
        ansicht.dienste = SimpleNamespace(
            server=SimpleNamespace(laeuft=True, exitcode=None, logdatei="server.log"), caddy=None, caddy_fehler=None,
            caddy_laeuft=False, abgestuerzt=False, adresse="https://192.168.8.10/", host="192.168.8.10", token="t",
            zertifikat=None, verbindung=Verbindung.LOKAL, ca_root=None,
            proxy=None,
        )
        ansicht.zeige_betrieb()
        ansicht._wird_beendet = True
        for health, erwartet in [
            ({"ok": True, "stt_bereit": False, "stt_fehler": False}, "Modell lädt..."),
            ({"ok": True, "stt_bereit": False, "stt_fehler": True}, "Modell konnte nicht geladen werden, Log: server.log"),
            ({"ok": True, "stt_bereit": True, "stt_fehler": False}, "bereit"),
            ({"ok": True, "stt_bereit": True, "stt_fehler": True}, "bereit"),  # bereit hat Vorrang
        ]:
            ansicht._health = health
            ansicht._aktualisiere()
            assert ansicht.stt_var.get() == erwartet
    finally:
        root.destroy()


def test_startansicht_ohne_zertifikat_starten_und_schliessen(tmp_path):
    root, ansicht, _ = _fenster(tmp_path)
    try:
        ansicht.hinweis_var.set("Neuer Einsatz.")
        ansicht._startet = True
        ansicht._fortschritt = "Zertifikat wird geholt..."
        ansicht._zeige_fortschritt()
        assert ansicht.hinweis_var.get() == "Zertifikat wird geholt..."
        assert ansicht.ohne_zertifikat_knopf.winfo_manager() == "grid"
        ansicht.ohne_zertifikat_knopf.invoke()
        assert ansicht._start_abbruch.is_set()

        ansicht._start_abbrechen()  # z.B. nach einem Startfehler
        assert ansicht.hinweis_var.get() == "Neuer Einsatz."
        assert ansicht.ohne_zertifikat_knopf.winfo_manager() == ""

        ansicht._startet = True
        ansicht._start_abbruch = threading.Event()
        ansicht.schliessen()  # bricht das Warten auf das Zertifikat ab, das Fenster schließt nach dem Start-Thread
        assert ansicht._start_abbruch.is_set() and ansicht._schliessen_nach_start
        assert root.winfo_exists()
    finally:
        root.destroy()


# --- Verbindungsart im Startfenster ---


def test_startseite_waehlt_verbindung_und_verweigert_desec_ohne_zertifikat_json(tmp_path):
    root, ansicht, _ = _fenster(tmp_path)
    try:
        assert ansicht.verbindung_wahl.get() == "Lokal"
        assert ansicht.verbindung_var.get().startswith(v.ERKLAERUNG["lokal"])
        assert v.NICHT_EINGERICHTET in ansicht.verbindung_var.get()
        ansicht.verbindung_wahl.set("deSEC")  # angeklickt: zurück auf lokal, der Grund bleibt sichtbar
        ansicht._verbindung_gewaehlt()
        assert ansicht.verbindung_wahl.get() == "Lokal" and ansicht._gewaehlte_verbindung() is Verbindung.LOKAL
        assert v.NICHT_EINGERICHTET in ansicht.verbindung_var.get()
    finally:
        root.destroy()


def test_startseite_erkennt_zertifikat_json_bei_offenem_fenster(tmp_path):
    root, ansicht, _ = _fenster(tmp_path)
    try:
        _einstellungen(tmp_path)  # nach dem Aufbau des Fensters angelegt
        ansicht.verbindung_wahl.set("deSEC")
        ansicht._verbindung_gewaehlt()
        assert ansicht.verbindung_wahl.get() == "deSEC" and ansicht._gewaehlte_verbindung() is Verbindung.DESEC
        assert ansicht.verbindung_var.get() == v.ERKLAERUNG["desec"]
        (tmp_path / z.EINSTELLUNGEN_DATEI).unlink()  # und wieder weg
        ansicht.verbindung_wahl.set("deSEC")
        ansicht._verbindung_gewaehlt()
        assert ansicht._gewaehlte_verbindung() is Verbindung.LOKAL and v.NICHT_EINGERICHTET in ansicht.verbindung_var.get()
    finally:
        root.destroy()


def test_startseite_mit_zertifikat_json_waehlt_desec_vor_und_erklaert(tmp_path):
    _einstellungen(tmp_path)
    root, ansicht, _ = _fenster(tmp_path)
    try:
        assert ansicht.verbindung_wahl.get() == "deSEC" and ansicht._gewaehlte_verbindung() is Verbindung.DESEC
        assert ansicht.verbindung_var.get() == v.ERKLAERUNG["desec"]
        ansicht.verbindung_wahl.set("Lokal")
        ansicht._verbindung_gewaehlt()
        assert ansicht.verbindung_var.get() == v.ERKLAERUNG["lokal"]
    finally:
        root.destroy()


def test_startseite_merkt_die_gespeicherte_wahl(tmp_path):
    _einstellungen(tmp_path)
    v.speichere_wahl(tmp_path, Verbindung.LOKAL)
    root, ansicht, _ = _fenster(tmp_path)
    try:
        assert ansicht.verbindung_wahl.get() == "Lokal"
    finally:
        root.destroy()


def test_start_speichert_die_wahl_und_uebergibt_sie(tmp_path, monkeypatch):
    _einstellungen(tmp_path)
    root, ansicht, _ = _fenster(tmp_path)
    try:
        ansicht.verbindung_wahl.set("Lokal")
        angefordert = {}
        monkeypatch.setattr(
            p, "dienste_fuer", lambda *a, **kw: angefordert.update(kw) or SimpleNamespace(starten=lambda: None)
        )
        monkeypatch.setattr(o, "vorbereiten", lambda *a: Startauftrag(KENNUNG, "Brand", tmp_path / "nas"))
        ansicht._zeige_analyse = lambda analyse: SimpleNamespace(erlaubt=True, rueckfrage=None)
        ansicht._gestartet = lambda ergebnis: None
        ansicht._nach_analyse(None)
        _warte_bis(lambda: "verbindung" in angefordert)
        assert angefordert["verbindung"] is Verbindung.LOKAL
        assert v.lade_wahl(tmp_path) is Verbindung.LOKAL
    finally:
        ansicht._wird_beendet = True
        root.destroy()


def _betrieb(tmp_path, **felder):
    """Betriebsansicht mit der lokalen CA, deren Root unter `data/caddy` liegt (noch nicht, wenn `root_da` fehlt)."""
    root, ansicht, ctk = _fenster(tmp_path)
    ansicht.auftrag = Startauftrag(KENNUNG, "Brand", tmp_path / "ablage")
    angaben = dict(
        server=SimpleNamespace(laeuft=True, exitcode=None, logdatei="server.log"), caddy=None, caddy_fehler=None,
        caddy_laeuft=True, abgestuerzt=False, adresse="https://192.168.8.10/", host="192.168.8.10", token="t",
        zertifikat=None, verbindung=Verbindung.LOKAL, ca_root=v.ca_root(tmp_path),
        proxy=None,
    ) | felder
    ansicht.dienste = SimpleNamespace(**angaben)
    ansicht.zeige_betrieb()
    ansicht._wird_beendet = True  # keine weiteren Takte
    ansicht._zugang = {"melder": "https://192.168.8.10/melder/#z=m", "elw": "https://192.168.8.10/elw/#z=e"}
    return root, ansicht


def _qr_bilder(eltern) -> list:
    """Alle Bilder im Fenster. Das Startfenster zeigt keine QR-Codes mehr, also gar keine."""
    import customtkinter as ctk

    bilder = []
    for kind in eltern.winfo_children():
        if isinstance(kind, ctk.CTkLabel) and kind.cget("image") is not None:
            bilder.append(kind)
        bilder += _qr_bilder(kind)
    return bilder


def _labels(ansicht) -> list[str]:
    import customtkinter as ctk

    return [k.cget("text") for k in ansicht.rahmen.winfo_children() if isinstance(k, ctk.CTkLabel)]


def test_betriebsansicht_mit_eigenem_proxy_zeigt_adresse_und_dauerhaften_hinweis(tmp_path):
    from app.starter.proxy import EigenerProxy

    proxy = EigenerProxy("https://meldi.beispiel.org", "192.168.8.10", 9000, ("192.168.8.2",))
    root, ansicht = _betrieb(
        tmp_path, proxy=proxy, caddy_laeuft=False, ca_root=None, adresse=f"{proxy.adresse}/", host="meldi.beispiel.org"
    )
    try:
        ansicht._aktualisiere()
        assert ansicht.caddy_var.get() == "Eigener Proxy, Meldi lauscht auf 192.168.8.10:9000"
        assert ansicht.hinweis.cget("text") == "\n".join(proxy.hinweise) and ansicht.hinweis.winfo_manager() == "grid"
        assert "unverschlüsselt" in ansicht.hinweis.cget("text") and ansicht.warnung.cget("text") == ""
        assert v.QR_HINWEIS in _labels(ansicht)  # die Adresse ist da, die QR-Codes gibt es unter »Zugang«
        root.update_idletasks()
        from app.starter import fenster

        # Die beiden Hinweise passen in das Fenster, sonst rutschen die Knöpfe heraus.
        assert ansicht.rahmen.winfo_reqheight() <= int(fenster._GROESSE_BETRIEB_ZERTIFIKAT.split("x")[1])
    finally:
        root.destroy()


def test_betriebsansicht_mit_eigenem_proxy_ohne_adresse_hat_hinweis_und_keinen_qr_verweis(tmp_path):
    from app.starter.proxy import ADRESSE_FEHLT, QR_FEHLT, EigenerProxy

    root, ansicht = _betrieb(
        tmp_path, proxy=EigenerProxy(), caddy_laeuft=False, ca_root=None, adresse="http://localhost:8000/",
        host="192.168.1.5",  # ein Loopback-Name würde mit Caddy warnen, hier zählt die Adresse aus den Einstellungen
    )
    try:
        ansicht._aktualisiere()
        assert ansicht.hinweis.cget("text") == ADRESSE_FEHLT and ansicht.warnung.cget("text") == ""
        assert QR_FEHLT in _labels(ansicht) and v.QR_HINWEIS not in _labels(ansicht)
        assert ansicht.caddy_var.get().startswith("Eigener Proxy")
    finally:
        root.destroy()


def test_betriebsansicht_mit_allen_hinweisen_passt_ins_fenster(tmp_path):
    from app.starter import fenster
    from app.starter.proxy import EigenerProxy

    proxy = EigenerProxy("", "192.168.8.10", 9000, ("192.168.8.2",))  # kein Loopback, keine Adresse: drei Hinweise
    root, ansicht = _betrieb(
        tmp_path, proxy=proxy, caddy_laeuft=False, ca_root=None, adresse=proxy.lokale_adresse, host="192.168.8.10"
    )
    try:
        ansicht._aktualisiere()
        assert len(proxy.hinweise) == 3 and ansicht.hinweis.cget("text") == "\n".join(proxy.hinweise)
        root.update_idletasks()
        assert ansicht.rahmen.winfo_reqheight() <= int(fenster._GROESSE_BETRIEB_ZERTIFIKAT.split("x")[1])
    finally:
        root.destroy()


def test_unbrauchbare_proxy_einstellung_bricht_ab_bevor_ein_einsatz_angelegt_wird(tmp_path, monkeypatch):
    from app.starter.proxy import ProxyFehler

    _einstellungen(tmp_path)
    root, ansicht, _ = _fenster(tmp_path)
    try:
        def fehler(_):
            raise ProxyFehler("einstellungen.json im Datenordner: port: Erwartet wird eine Zahl von 1 bis 65535.")

        gemeldet = []
        monkeypatch.setattr(p, "eigener_proxy", fehler)
        monkeypatch.setattr(o, "vorbereiten", lambda *a: pytest.fail("Einsatz angelegt trotz Fehler"))
        ansicht._zeige_analyse = lambda analyse: SimpleNamespace(erlaubt=True, rueckfrage=None)
        ansicht._start_fehler = gemeldet.append
        ansicht._nach_analyse(None)
        _warte_bis(lambda: root.update() or gemeldet)  # die Ergebnisse holt der Tk-Takt
        assert str(gemeldet[0]).startswith("einstellungen.json im Datenordner: port: ")
    finally:
        ansicht._wird_beendet = True
        root.destroy()


def test_bei_desec_gibt_es_keinen_zertifikat_qr(tmp_path):
    root, ansicht = _betrieb(
        tmp_path, ca_root=None, verbindung=Verbindung.DESEC, host=NAME, adresse=f"https://{NAME}/",
        zertifikat=_stand(tmp_path, _zertifikat(tmp_path, tage=60)),
    )
    try:
        ansicht._aktualisiere()
        assert ansicht.caddy_var.get() == "läuft, deSEC"
        assert _qr_bilder(ansicht.rahmen) == []
        assert ansicht.dienste.ca_root is None  # so liefert auch die ELW-Ansicht keinen Zertifikat-Code (test_api.py)
    finally:
        root.destroy()


def test_rueckfall_auf_die_lokale_ca_ist_gelb_und_hat_den_zertifikat_qr(tmp_path):
    stand = _stand(tmp_path, None, aktiv=False)
    root, ansicht = _betrieb(tmp_path, verbindung=Verbindung.DESEC, zertifikat=stand)
    try:
        ansicht._aktualisiere()
        assert ansicht.caddy_var.get() == "läuft, lokale CA statt deSEC"
        gelb = ansicht._caddy_feld.cget("text_color")
        ansicht.dienste.verbindung = Verbindung.LOKAL
        ansicht._aktualisiere()
        assert ansicht._caddy_feld.cget("text_color") != gelb and ansicht.caddy_var.get() == "läuft, Lokal"
    finally:
        root.destroy()


@pytest.mark.parametrize("host", ["localhost", "127.0.1.1"])
def test_betriebsansicht_warnt_bei_unbrauchbarem_host(tmp_path, host):
    root, ansicht = _betrieb(tmp_path, host=host)
    try:
        ansicht._aktualisiere()
        assert ansicht.warnung.cget("text") == "Handys erreichen diese Adresse nicht. MELDI_HOST setzen."
        ansicht.dienste.host = "192.168.8.10"
        ansicht._aktualisiere()
        assert ansicht.warnung.cget("text") == ""
    finally:
        root.destroy()


# --- Schrift des Startfensters -----------------------------------------------------------------------------------


def _text_konstanten(datei: Path):
    """Alle Textkonstanten einer Datei außer den Docstrings: (Zeile, Text)."""
    baum = ast.parse(datei.read_text(encoding="utf-8"))
    docstrings = set()
    for knoten in ast.walk(baum):
        if isinstance(knoten, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
            ersterstatement = knoten.body[0] if knoten.body else None
            if isinstance(ersterstatement, ast.Expr) and isinstance(ersterstatement.value, ast.Constant):
                docstrings.add(id(ersterstatement.value))
    for knoten in ast.walk(baum):
        if isinstance(knoten, ast.Constant) and isinstance(knoten.value, str) and id(knoten) not in docstrings:
            yield knoten.lineno, knoten.value


def test_texte_des_startfensters_nur_latin1():
    """Tk ohne Xft (uv-Python unter Linux) zeigt jedes Zeichen über U+00FF als Müll, etwa „ “ – … statt »«, - und ..."""
    funde = [
        f"{datei.name}:{zeile}: {zeichen!r} (U+{ord(zeichen):04X})"
        for datei in sorted((PROJECT_DIR / "backend" / "app" / "starter").glob("*.py"))
        for zeile, text in _text_konstanten(datei)
        for zeichen in sorted({z for z in text if ord(z) > 0xFF})
    ]
    assert not funde, "Zeichen über U+00FF im Startfenster:\n" + "\n".join(funde)


def test_darstellbar_ersetzt_zeichen_ueber_latin1():
    assert farben.darstellbar("Brand – „Halle“ …") == "Brand - »Halle« ..."
    assert farben.darstellbar("it’s ‚a‘ — Übung ß") == "it's ,a' - Übung ß"
    assert farben.darstellbar("ｆｕｌｌ ✓ 火") == "full ? ?"  # Rest über Zerlegung, sonst ein Fragezeichen
    assert farben.darstellbar("Brandübung") == "Brandübung"

