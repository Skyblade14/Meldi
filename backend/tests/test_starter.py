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
            erneuerung_noetig=lambda: False,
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

# Stellvertreter für lego, gesteuert über FAKE_LEGO: erfolg (Zertifikat für alle --domains an den festen Pfad),
# nur_erster, falscher_name, nichts (Erfolg ohne Zertifikat), fehler, haengt.
FAKE_LEGO = """
import json, os, sys, time
from datetime import UTC, datetime, timedelta
from pathlib import Path

argumente = sys.argv[1:]
with open(os.environ["FAKE_LEGO_PROTOKOLL"], "a", encoding="utf-8") as f:
    f.write(json.dumps({
        "argv": argumente,
        "token": os.environ.get("DESEC_TOKEN"),
        "propagation": os.environ.get("DESEC_PROPAGATION_TIMEOUT"),
    }) + "\\n")
art = os.environ.get("FAKE_LEGO", "erfolg")
print("lego startet", flush=True)
if art == "haengt":
    time.sleep(30)
if art == "fehler":
    print("acme: error", flush=True)
    sys.exit(1)
if art == "nichts":
    sys.exit(0)

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

namen = [argumente[i + 1] for i, a in enumerate(argumente) if a == "--domains"]
if art == "nur_erster":
    namen = namen[:1]
if art == "falscher_name":
    namen = ["anders.beispiel.dedyn.io"]
ordner = Path(argumente[argumente.index("--path") + 1]) / "certificates"
ordner.mkdir(parents=True, exist_ok=True)
schluessel = ec.generate_private_key(ec.SECP256R1())
name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, namen[0])])
jetzt = datetime.now(UTC)
zertifikat = (
    x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(schluessel.public_key())
    .serial_number(x509.random_serial_number()).not_valid_before(jetzt - timedelta(hours=1))
    .not_valid_after(jetzt + timedelta(days=90))
    .add_extension(x509.SubjectAlternativeName([x509.DNSName(n) for n in namen]), critical=False)
    .sign(schluessel, hashes.SHA256())
)
(ordner / "meldi.crt").write_bytes(zertifikat.public_bytes(serialization.Encoding.PEM))
(ordner / "meldi.key").write_bytes(schluessel.private_bytes(
    serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
))
print("fertig", flush=True)
"""


def _einstellungen(data_dir: Path, **daten) -> Path:
    pfad = data_dir / "zertifikat.json"
    pfad.write_text(json.dumps({"namen": [NAME], "desec_token": TOKEN} | daten), encoding="utf-8")
    return pfad


def _zertifikat(
    data_dir: Path, namen=(NAME,), tage=89, ab_tage=1, kette=False, aussteller="Meldi Test"
) -> z.Zertifikatsdaten:
    """Selbst signiert, Laufzeit relativ zu JETZT. Mit `kette` folgt ein zweites Zertifikat wie das Zwischenzertifikat."""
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
        return schluessel, bauer.sign(schluessel, hashes.SHA256())

    schluessel, zertifikat = erzeuge(namen, JETZT - timedelta(days=ab_tage), JETZT + timedelta(days=tage))
    pem = zertifikat.public_bytes(serialization.Encoding.PEM)
    if kette:
        pem += erzeuge(["zwischen.beispiel.dedyn.io"], JETZT, JETZT + timedelta(days=900))[1].public_bytes(
            serialization.Encoding.PEM
        )
    crt, key = z.zertifikat_pfade(data_dir)
    crt.parent.mkdir(parents=True, exist_ok=True)
    crt.write_bytes(pem)
    key.write_bytes(schluessel.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    ))
    return z.lies_zertifikat(crt)


@pytest.fixture
def fake_lego(tmp_path, monkeypatch):
    """Kommando für lego und Protokoll seiner Aufrufe. Art per `fake_lego.art = "fehler"` usw."""
    skript = tmp_path / "fake_lego.py"
    skript.write_text(FAKE_LEGO, encoding="utf-8")
    protokoll = tmp_path / "fake_lego.jsonl"
    monkeypatch.setenv("FAKE_LEGO_PROTOKOLL", str(protokoll))
    monkeypatch.delenv("FAKE_LEGO", raising=False)

    class Fake:
        kommando = [sys.executable, str(skript)]

        @property
        def art(self):
            return os.environ.get("FAKE_LEGO", "erfolg")

        @art.setter
        def art(self, wert):
            monkeypatch.setenv("FAKE_LEGO", wert)

        @property
        def aufrufe(self) -> list[dict]:
            if not protokoll.exists():
                return []
            return [json.loads(zeile) for zeile in protokoll.read_text(encoding="utf-8").splitlines()]

    return Fake()


@pytest.fixture
def kein_dns(monkeypatch):
    """Tests laufen ohne Netz: Jede Namensauflösung scheitert."""
    def fehler(_):
        raise OSError("kein DNS im Test")

    monkeypatch.setattr(z.socket, "gethostbyname_ex", fehler)


def _stand(data_dir: Path, zertifikat=None, **felder) -> z.Stand:
    felder = {"einstellungen": z.Einstellungen((NAME,), TOKEN), "aktiv": True, "dns_ok": True} | felder
    return z.Stand(data_dir, data_dir / "logs", zertifikat=zertifikat, **felder)


def _paare(argv: list[str]) -> list[tuple[str, str]]:
    return list(zip(argv, argv[1:]))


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
])
def test_fehlerhafte_zertifikat_json(tmp_path, inhalt):
    (tmp_path / "zertifikat.json").write_text(inhalt, encoding="utf-8")
    with pytest.raises(z.EinstellungsFehler) as fehler:
        z.lade_einstellungen(tmp_path)
    assert TOKEN not in str(fehler.value) and str(fehler.value)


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


@pytest.mark.parametrize("email, server", [(None, None), ("elw@beispiel.dedyn.io", "letsencrypt-staging")])
def test_lego_kommando(tmp_path, email, server):
    e = z.Einstellungen((NAME, MOBIL), TOKEN, email, server)
    k = z.lego_kommando(e, tmp_path, ["lego"])
    assert k[:4] == ["lego", "--log.format", "text", "run"]  # globale Optionen vor `run`
    assert TOKEN not in " ".join(k)
    paare = _paare(k)
    assert [b for a, b in paare if a == "--domains"] == [NAME, MOBIL]
    assert ("--cert.name", "meldi") in paare and ("--dns", "desec") in paare
    assert ("--path", str(tmp_path / "zertifikat")) in paare
    assert ("--renew-days", str(z.ERNEUERN_TAGE)) in paare and z.ERNEUERN_TAGE == 30
    assert {"--accept-tos", "--force-cert-domains", "--no-random-sleep"} <= set(k)
    assert "--renew-force" not in k
    assert (("--email", email) in paare) == (email is not None) and ("--email" in k) == (email is not None)
    assert (("--server", server) in paare) == (server is not None) and ("--server" in k) == (server is not None)
    assert z.lego_kommando(e, tmp_path, ["lego"], erzwingen=True)[-1] == "--renew-force"


def test_token_nur_in_der_umgebung_von_lego(tmp_path):
    e = z.Einstellungen((NAME,), TOKEN)
    lego = z.lego_umgebung(e, {"PATH": "x", "MELDI_STARTER_TOKEN": "s"})
    assert lego == {"PATH": "x", "DESEC_TOKEN": TOKEN, "DESEC_PROPAGATION_TIMEOUT": str(z.PROPAGATION_TIMEOUT)}

    basis = {"PATH": "x", "DESEC_TOKEN": "alt", "MELDI_STARTER_TOKEN": "s"}
    server = p.server_umgebung(tmp_path, Startauftrag(KENNUNG, "Brand", tmp_path), basis)
    assert "DESEC_TOKEN" not in server
    stand = _stand(tmp_path)
    for caddy in (p.caddy_umgebung(NAME, tmp_path, stand, basis), p.caddy_umgebung("192.168.8.10", tmp_path, None, basis)):
        assert "DESEC_TOKEN" not in caddy and "MELDI_STARTER_TOKEN" not in caddy and TOKEN not in caddy.values()


def test_zeitgrenzen_passen_zusammen():
    # lego soll selbst mit einer Meldung aufgeben, bevor die Zeitgrenze es abschießt.
    assert z.PROPAGATION_TIMEOUT < z.ZEITGRENZE_START < z.ZEITGRENZE_HINTERGRUND
    assert z.ZEITGRENZE_START - z.PROPAGATION_TIMEOUT >= 60


def test_caddy_umgebung_im_zertifikat_betrieb(tmp_path):
    u = p.caddy_umgebung(NAME, tmp_path, _stand(tmp_path), {})
    crt, key = z.zertifikat_pfade(tmp_path)
    assert u == {
        "MELDI_HOST": NAME, "MELDI_CADDY_DIR": (tmp_path / "caddy").as_posix(),
        "MELDI_TLS_CERT": crt.as_posix(), "MELDI_TLS_KEY": key.as_posix(),
    }
    assert "\\" not in u["MELDI_TLS_CERT"] and "\\" not in u["MELDI_CADDY_DIR"]
    assert p.caddy_umgebung("192.168.8.10", tmp_path, None, {"MELDI_TLS_CERT": "alt"}) == {
        "MELDI_HOST": "192.168.8.10", "MELDI_CADDY_DIR": (tmp_path / "caddy").as_posix()
    }


@pytest.mark.skipif(p.caddy_programm() is None, reason="caddy nicht installiert")
def test_caddyfile_zertifikat_ist_mit_der_startfenster_umgebung_gueltig(tmp_path):
    """Caddy lädt die Zertifikatsdateien schon beim Validieren: Ein Tippfehler im Caddyfile oder in den Variablen
    fiele sonst erst beim ersten echten deSEC-Start auf. Umgebung wie im Startfenster, Zertifikat wertlos."""
    _zertifikat(tmp_path)
    umgebung = p.caddy_umgebung(NAME, tmp_path, _stand(tmp_path), dict(os.environ))
    kommando = [p.caddy_programm(), "validate", "--adapter", "caddyfile", "--config"]
    ok = subprocess.run([*kommando, str(p.CADDYFILE_ZERTIFIKAT)], env=umgebung, capture_output=True, text=True)
    assert ok.returncode == 0, ok.stderr
    # Ohne die Zertifikatsdateien scheitert es, die Prüfung ist also nicht leer
    z.zertifikat_pfade(tmp_path)[0].unlink()
    assert subprocess.run([*kommando, str(p.CADDYFILE_ZERTIFIKAT)], env=umgebung, capture_output=True).returncode != 0


def test_lies_zertifikat(tmp_path):
    daten = _zertifikat(tmp_path, namen=(NAME, MOBIL), tage=60, kette=True)
    assert daten.namen == {NAME, MOBIL} and not daten.staging
    assert daten.gueltig_bis.tzinfo is not None
    assert abs(daten.gueltig_bis - (JETZT + timedelta(days=60))) < timedelta(seconds=1)
    assert z.gueltig_bis(z.zertifikat_pfade(tmp_path)[0]) == daten.gueltig_bis
    kaputt = tmp_path / "kaputt.crt"
    kaputt.write_text("kein Zertifikat", encoding="utf-8")
    assert z.lies_zertifikat(kaputt) is None and z.lies_zertifikat(tmp_path / "fehlt.crt") is None
    assert _zertifikat(tmp_path, aussteller=STAGING_AUSSTELLER).staging


def test_zertifikat_ohne_schluessel_zaehlt_nicht(tmp_path):
    _zertifikat(tmp_path)
    z.zertifikat_pfade(tmp_path)[1].unlink()
    assert z.vorhandenes_zertifikat(tmp_path) is None


@pytest.mark.parametrize("zertifikat, namen, server, brauchbar, erneuern", [
    (None, (NAME,), None, False, True),
    ({"tage": -1}, (NAME,), None, False, True),  # abgelaufen
    ({"namen": (MOBIL,)}, (NAME,), None, False, True),  # gilt nicht für den WLAN-Namen
    ({"namen": ()}, (NAME,), None, False, True),  # ohne SAN
    ({"tage": 89}, (NAME,), None, True, False),  # frisch
    ({"tage": 31}, (NAME,), None, True, False),
    ({"tage": 30}, (NAME,), None, True, True),  # Erneuerungsfenster
    ({"tage": 5}, (NAME,), None, True, True),  # bald ablaufend
    ({"namen": (NAME,)}, (NAME, MOBIL), None, True, True),  # Name dazugekommen
    ({"namen": (NAME, MOBIL)}, (NAME,), None, True, True),  # Name weggefallen
    ({"namen": (MOBIL, NAME)}, (NAME, MOBIL), None, True, False),  # Reihenfolge egal
    ({"aussteller": STAGING_AUSSTELLER}, (NAME,), None, False, True),  # Staging, aber echter Server verlangt
    ({"aussteller": STAGING_AUSSTELLER}, (NAME,), "letsencrypt", False, True),
    ({"aussteller": STAGING_AUSSTELLER}, (NAME,), "letsencrypt-staging", True, False),  # zum Ausprobieren
    ({"aussteller": STAGING_AUSSTELLER}, (NAME,), STAGING_URL, True, False),
    ({}, (NAME,), "letsencrypt-staging", True, False),  # echtes Zertifikat taugt immer
])
def test_entscheidung(tmp_path, zertifikat, namen, server, brauchbar, erneuern):
    daten = _zertifikat(tmp_path, **zertifikat) if zertifikat is not None else None
    lage = z.lage(z.Einstellungen(namen, TOKEN, server=server), daten, JETZT)
    assert (lage.brauchbar, lage.erneuern) == (brauchbar, erneuern)
    assert (lage.ursache is None) == (brauchbar and not erneuern)


# --- besorgen ---


def test_besorgen_abbruch_beendet_lego(tmp_path, fake_lego):
    fake_lego.art = "haengt"
    abbruch = threading.Event()
    abbruch.set()
    beginn = time.monotonic()
    ergebnis = z.besorgen(z.Einstellungen((NAME,), TOKEN), tmp_path, tmp_path / "logs", 60,
                          programm=fake_lego.kommando, abbruch=abbruch)
    assert ergebnis == z.Ergebnis(False, "abgebrochen")
    assert time.monotonic() - beginn < 10  # das Fake schliefe 30 s
    assert b"--- abgebrochen ---" in (tmp_path / "logs" / "lego.log").read_bytes()


def test_besorgen_lego_nicht_startbar(tmp_path):
    ergebnis = z.besorgen(z.Einstellungen((NAME,), TOKEN), tmp_path, tmp_path / "logs",
                          programm=[str(tmp_path / "gibtsnicht")])
    assert not ergebnis.erfolgreich and ergebnis.meldung.startswith("lego konnte nicht gestartet werden")


def test_besorgen_log_nicht_anlegbar(tmp_path, fake_lego):
    (tmp_path / "logs").write_bytes(b"")  # eine Datei, wo der Ordner hin soll
    ergebnis = z.besorgen(z.Einstellungen((NAME,), TOKEN), tmp_path, tmp_path / "logs", programm=fake_lego.kommando)
    assert not ergebnis.erfolgreich and ergebnis.meldung.startswith("Log für lego nicht anlegbar")
    assert fake_lego.aufrufe == []


# --- Ablauf beim Start ---


def test_ohne_brauchbares_zertifikat_holt_lego_es_vor_dem_start(tmp_path, fake_lego, kein_dns):
    _einstellungen(tmp_path, namen=[NAME, MOBIL])
    gemeldet: list[str] = []
    stand = z.beim_start(tmp_path, tmp_path / "logs", melde=gemeldet.append, programm=fake_lego.kommando)
    assert stand.aktiv and stand.erneuerung.erfolgreich and gemeldet == ["Zertifikat wird geholt..."]
    assert stand.zertifikat.namen == {NAME, MOBIL}
    assert not stand.erneuern_noetig()
    (aufruf,) = fake_lego.aufrufe
    assert aufruf["token"] == TOKEN and TOKEN not in " ".join(aufruf["argv"])
    assert aufruf["propagation"] == str(z.PROPAGATION_TIMEOUT)
    assert [b for a, b in _paare(aufruf["argv"]) if a == "--domains"] == [NAME, MOBIL]
    assert "--renew-force" not in aufruf["argv"]  # es gab noch keins
    log = (tmp_path / "logs" / "lego.log").read_bytes()
    assert b"--- Start" in log and b"fertig" in log and TOKEN.encode() not in log
    anzeige = stand.anzeige()
    assert anzeige.zeile.startswith("gültig bis ")
    assert [m.text for m in anzeige.meldungen] == [f"DNS-Eintrag zeigt nicht auf diesen Rechner ({NAME})."]


@pytest.mark.parametrize("vorher", [
    {"namen": ("anders.beispiel.dedyn.io",)},
    {"aussteller": STAGING_AUSSTELLER},
    {"tage": -1},
    "ohne_schluessel",
])
def test_unbrauchbares_vorhandenes_zertifikat_wird_erzwungen(tmp_path, fake_lego, kein_dns, vorher):
    _einstellungen(tmp_path)
    _zertifikat(tmp_path, **(vorher if isinstance(vorher, dict) else {}))
    if vorher == "ohne_schluessel":
        z.zertifikat_pfade(tmp_path)[1].unlink()
    stand = z.beim_start(tmp_path, tmp_path / "logs", programm=fake_lego.kommando)
    assert stand.aktiv and not stand.zertifikat.staging
    (aufruf,) = fake_lego.aufrufe
    assert aufruf["argv"][-1] == "--renew-force"


@pytest.mark.parametrize("art, ursache", [
    ("fehler", "lego endete mit Code 1"),
    ("haengt", "keine Antwort nach"),
    ("nichts", "lego meldet Erfolg, das Zertifikat ist aber nicht brauchbar (noch keins geholt)"),
    ("falscher_name", f"lego meldet Erfolg, das Zertifikat ist aber nicht brauchbar (gilt nicht für {NAME})"),
])
def test_lego_scheitert_vor_dem_start(tmp_path, fake_lego, kein_dns, art, ursache):
    _einstellungen(tmp_path)
    fake_lego.art = art
    beginn = time.monotonic()
    stand = z.beim_start(tmp_path, tmp_path / "logs", programm=fake_lego.kommando, zeitgrenze=0.5)
    assert time.monotonic() - beginn < 10  # die Zeitgrenze greift, das Fake schliefe 30 s
    assert not stand.aktiv and not stand.erneuerung.erfolgreich and not stand.erneuern_noetig()
    anzeige = stand.anzeige()
    assert anzeige.zeile == "keins, lokale Zertifizierungsstelle"
    ((stufe, text),) = [(m.stufe, m.text) for m in anzeige.meldungen]
    assert stufe == z.Stufe.FEHLER
    assert text.startswith("Kein Zertifikat: Handys ohne installiertes Zertifikat kommen nicht hinein (" + ursache)


def test_ohne_zertifikat_starten_bricht_lego_ab(tmp_path, fake_lego, kein_dns):
    _einstellungen(tmp_path)
    fake_lego.art = "haengt"
    abbruch = threading.Event()
    abbruch.set()  # „Ohne Zertifikat starten“ gedrückt
    stand = z.beim_start(tmp_path, tmp_path / "logs", programm=fake_lego.kommando, abbruch=abbruch)
    assert not stand.aktiv and stand.erneuerung == z.Ergebnis(False, "abgebrochen")


def test_lego_erfolg_aber_zweiter_name_fehlt_ist_sichtbar(tmp_path, fake_lego, kein_dns):
    _einstellungen(tmp_path, namen=[NAME, MOBIL])
    fake_lego.art = "nur_erster"
    stand = z.beim_start(tmp_path, tmp_path / "logs", programm=fake_lego.kommando)
    assert stand.aktiv and not stand.erneuerung.erfolgreich  # brauchbar für den WLAN-Namen
    assert "passt aber noch nicht (Namen passen nicht zu zertifikat.json)" in stand.anzeige().zeile
    assert not stand.erneuern_noetig()  # nicht gleich noch einmal


def test_lego_nicht_gefunden(tmp_path, monkeypatch, kein_dns):
    _einstellungen(tmp_path)
    monkeypatch.setattr(z, "lego_programm", lambda: None)
    stand = z.beim_start(tmp_path, tmp_path / "logs")
    assert not stand.aktiv and stand.erneuerung.meldung == "lego nicht gefunden"


def test_frisches_zertifikat_startet_lego_nicht(tmp_path, fake_lego, kein_dns):
    _einstellungen(tmp_path)
    _zertifikat(tmp_path, tage=60)
    stand = z.beim_start(tmp_path, tmp_path / "logs", programm=fake_lego.kommando)
    assert stand.aktiv and stand.erneuerung is None and not stand.erneuern_noetig()
    d = p.Dienste(_befehl(tmp_path, LAEUFT), None, tmp_path / "logs", NAME, zertifikat=stand)
    d.zertifikat_erneuern()
    assert fake_lego.aufrufe == []


def test_staging_zum_ausprobieren(tmp_path, kein_dns, fake_lego):
    _einstellungen(tmp_path, server="letsencrypt-staging")
    _zertifikat(tmp_path, tage=60, aussteller=STAGING_AUSSTELLER)
    stand = z.beim_start(tmp_path, tmp_path / "logs", programm=fake_lego.kommando)
    assert stand.aktiv and fake_lego.aufrufe == []
    texte = [(m.stufe, m.text) for m in stand.anzeige().meldungen]
    assert (z.Stufe.WARNUNG, "Test-Zertifikat (Staging): Handys vertrauen ihm nicht.") in texte


# --- Erneuerung im Betrieb ---


def test_erneuerung_nach_dem_start_startet_caddy_neu(tmp_path, fake_lego, kein_dns):
    _einstellungen(tmp_path)
    alt = _zertifikat(tmp_path, tage=20)
    stand = z.beim_start(tmp_path, tmp_path / "logs", programm=fake_lego.kommando)
    assert stand.aktiv and stand.erneuern_noetig() and fake_lego.aufrufe == []  # Start wartet nicht auf lego

    d = p.Dienste(_befehl(tmp_path, LAEUFT), _befehl(tmp_path, LAEUFT, name="caddy"), tmp_path / "logs", NAME,
                  zertifikat=stand)
    d.starten()
    try:
        vorher = d.caddy._prozess.pid
        assert d.erneuerung_noetig()
        d.zertifikat_erneuern()
        (aufruf,) = fake_lego.aufrufe
        assert "--renew-force" not in aufruf["argv"]  # das alte war brauchbar
        assert stand.zertifikat.gueltig_bis > alt.gueltig_bis and not d.erneuerung_noetig()
        assert d.caddy_laeuft and d.caddy._prozess.pid != vorher and not d.abgestuerzt
    finally:
        d.stoppen(5)


@pytest.mark.parametrize("art, tage, gelb, meldung", [
    ("fehler", 20, False, "lego endete mit Code 1"),
    ("fehler", 10, True, "lego endete mit Code 1"),
    ("nichts", 20, False, "lego meldet Erfolg, das Zertifikat passt aber noch nicht (läuft am"),  # unverändert
])
def test_fehlgeschlagene_erneuerung_blockiert_nichts(tmp_path, fake_lego, kein_dns, art, tage, gelb, meldung):
    _einstellungen(tmp_path)
    alt = _zertifikat(tmp_path, tage=tage)
    fake_lego.art = art
    stand = z.beim_start(tmp_path, tmp_path / "logs", programm=fake_lego.kommando)
    stand.dns_ok = True
    assert stand.erneuere() is False  # kein Neustart von Caddy
    assert stand.aktiv and stand.zertifikat == alt and not stand.erneuern_noetig()
    anzeige = stand.anzeige()
    assert f"Erneuerung fehlgeschlagen: {meldung}" in anzeige.zeile
    meldungen = [(m.stufe, m.text) for m in anzeige.meldungen]
    assert meldungen == ([(z.Stufe.WARNUNG, "Erneuerung fehlgeschlagen, Internet prüfen.")] if gelb else [])


def test_erneuerung_liefert_falschen_namen(tmp_path, fake_lego, kein_dns):
    _einstellungen(tmp_path)
    alt = _zertifikat(tmp_path, tage=20)
    fake_lego.art = "falscher_name"
    stand = z.beim_start(tmp_path, tmp_path / "logs", programm=fake_lego.kommando)
    assert stand.erneuere() is False and stand.zertifikat == alt  # Caddy behält das alte
    assert "nicht brauchbar (gilt nicht für" in stand.erneuerung.meldung


def test_stoppen_beendet_laufende_erneuerung(tmp_path, fake_lego, kein_dns):
    _einstellungen(tmp_path)
    _zertifikat(tmp_path, tage=20)
    fake_lego.art = "haengt"
    stand = z.beim_start(tmp_path, tmp_path / "logs", programm=fake_lego.kommando)
    caddy = _befehl(tmp_path, LAEUFT, name="caddy")
    d = p.Dienste(_befehl(tmp_path, LAEUFT), caddy, tmp_path / "logs", NAME, zertifikat=stand)
    d.starten()
    faden = threading.Thread(target=d.zertifikat_erneuern)
    faden.start()
    try:
        log = tmp_path / "logs" / "lego.log"
        _warte_bis(lambda: log.exists() and b"lego startet" in log.read_bytes())
        assert stand.erneuert_gerade and "wird erneuert" in stand.anzeige().zeile
        beginn = time.monotonic()
        d.stoppen(5)
        assert time.monotonic() - beginn < 10  # das Fake schliefe 30 s
    finally:
        faden.join(10)
    assert not faden.is_alive()
    assert stand.erneuerung == z.Ergebnis(False, "abgebrochen")
    assert not d.caddy.laeuft and not d.server.laeuft  # kein Neustart nach dem Beenden
    assert not d.erneuerung_noetig()


def test_zertifikat_laeuft_im_betrieb_ab(tmp_path):
    daten = _zertifikat(tmp_path, tage=20)
    stand = _stand(tmp_path, daten, letzter_versuch=JETZT)
    assert stand.anzeige(JETZT).meldungen == ()
    bald = stand.anzeige(daten.gueltig_bis - timedelta(days=10))
    assert bald.zeile.startswith("gültig bis ")
    assert [m.stufe for m in bald.meldungen] == [z.Stufe.WARNUNG] and "läuft am" in bald.meldungen[0].text
    abgelaufen = stand.anzeige(daten.gueltig_bis + timedelta(hours=1))
    assert abgelaufen.zeile.startswith("abgelaufen am ")
    assert [m.stufe for m in abgelaufen.meldungen] == [z.Stufe.FEHLER]


@pytest.mark.parametrize("rest_tage, versuch_vor_stunden, erwartet", [
    (20, 48, False),  # im Einsatz keine Erneuerung ohne Not
    (7, 48, True),  # kurz vor dem Ablauf
    (7, 12, False),  # höchstens einmal am Tag
    (-1, 25, True),  # schon abgelaufen
])
def test_erneuerung_im_einsatz_nur_im_notfall(tmp_path, rest_tage, versuch_vor_stunden, erwartet):
    daten = _zertifikat(tmp_path, tage=40)
    jetzt = daten.gueltig_bis - timedelta(days=rest_tage)
    stand = _stand(tmp_path, daten, letzter_versuch=jetzt - timedelta(hours=versuch_vor_stunden))
    assert stand.erneuern_noetig(jetzt) is erwartet


def test_notfall_erneuerung_im_betrieb(tmp_path, fake_lego):
    _einstellungen(tmp_path)
    daten = _zertifikat(tmp_path, tage=40)
    jetzt = daten.gueltig_bis - timedelta(days=5)
    stand = _stand(tmp_path, daten, letzter_versuch=jetzt - timedelta(days=2), programm=fake_lego.kommando)
    d = p.Dienste(_befehl(tmp_path, LAEUFT), _befehl(tmp_path, LAEUFT, name="caddy"), tmp_path / "logs", NAME,
                  zertifikat=stand)
    d.starten()
    try:
        vorher = d.caddy._prozess.pid
        d.zertifikat_erneuern(jetzt)
        assert len(fake_lego.aufrufe) == 1 and stand.letzter_versuch == jetzt
        assert d.caddy._prozess.pid != vorher and stand.zertifikat != daten
        assert not d.erneuerung_noetig(jetzt + timedelta(hours=1))
    finally:
        d.stoppen(5)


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


# --- Dienste ---


def test_dienste_im_zertifikat_betrieb(tmp_path, monkeypatch, fake_lego, kein_dns):
    _einstellungen(tmp_path, namen=[NAME, MOBIL])
    _zertifikat(tmp_path, namen=(NAME, MOBIL), tage=60)
    monkeypatch.setattr(p, "caddy_kommando", lambda datei: [sys.executable, "-c", "pass", str(datei)])
    monkeypatch.setenv("MELDI_HOST", "192.168.8.10")  # das Zertifikat gilt nur für seine Namen
    monkeypatch.setenv("DESEC_TOKEN", "alt")
    d = p.dienste_fuer(tmp_path, Startauftrag(KENNUNG, "Brand", tmp_path / "nas"), lego=fake_lego.kommando)
    assert fake_lego.aufrufe == []
    assert d.host == NAME and d.zertifikat.aktiv
    assert d.server.befehl.umgebung["MELDI_ADRESSE"] == f"https://{NAME}"
    assert d.caddy.befehl.kommando[-1] == str(p.CADDYFILE_ZERTIFIKAT)
    caddy = d.caddy.befehl.umgebung
    assert caddy["MELDI_HOST"] == NAME and caddy["MELDI_TLS_CERT"].endswith("certificates/meldi.crt")
    for umgebung in (d.server.befehl.umgebung, caddy):
        assert "DESEC_TOKEN" not in umgebung and TOKEN not in umgebung.values()


def test_dienste_mit_fehlerhafter_zertifikat_json_starten_lokal(tmp_path, monkeypatch, fake_lego):
    """deSEC ist dann nicht wählbar (siehe test_verbindung), der Start geht mit der lokalen CA weiter."""
    (tmp_path / "zertifikat.json").write_text(json.dumps({"namen": [NAME], "desec_token": ""}), encoding="utf-8")
    monkeypatch.setattr(p, "caddy_kommando", lambda datei: [sys.executable, "-c", "pass", str(datei)])
    monkeypatch.setattr(p, "meldi_host", lambda: "192.168.8.10")
    d = p.dienste_fuer(tmp_path, Startauftrag(KENNUNG, "Brand", tmp_path / "nas"), lego=fake_lego.kommando)
    assert fake_lego.aufrufe == [] and d.host == "192.168.8.10" and d.zertifikat is None
    assert d.caddy.befehl.kommando[-1] == str(p.CADDYFILE) and "MELDI_TLS_CERT" not in d.caddy.befehl.umgebung


def test_dienste_ohne_zertifikat_json_wie_bisher(tmp_path, monkeypatch):
    monkeypatch.setattr(p, "caddy_kommando", lambda datei: [sys.executable, "-c", "pass", str(datei)])
    monkeypatch.setattr(p, "meldi_host", lambda: "192.168.8.10")
    d = p.dienste_fuer(tmp_path, Startauftrag(KENNUNG, "Brand", tmp_path / "nas"))
    assert d.zertifikat is None and d.host == "192.168.8.10" and not d.erneuerung_noetig()
    assert d.caddy.befehl.kommando[-1] == str(p.CADDYFILE)
    assert not (tmp_path / "logs" / "lego.log").exists()


def test_caddy_kommando_nennt_den_adapter(monkeypatch):
    monkeypatch.setattr(p.shutil, "which", lambda _: "/usr/bin/caddy")
    monkeypatch.setattr(p, "PROJECT_DIR", Path("/gibtsnicht"))
    assert p.caddy_kommando(p.CADDYFILE_ZERTIFIKAT) == [
        "/usr/bin/caddy", "run", "--adapter", "caddyfile", "--config", str(p.CADDYFILE_ZERTIFIKAT)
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


def test_dns_pruefung_haengt_nicht(tmp_path, fake_lego):
    los = threading.Event()

    def haengt(_):
        los.wait(10)
        raise OSError("offline")

    try:
        beginn = time.monotonic()
        assert z.dns_zeigt_hierher(NAME, haengt, zeitgrenze=0.1) is False
        _einstellungen(tmp_path)
        _zertifikat(tmp_path, tage=60)
        stand = z.beim_start(tmp_path, tmp_path / "logs", programm=fake_lego.kommando, resolver=haengt,
                             dns_zeitgrenze=0.1)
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

    assert gemeinsam("Caddyfile") == gemeinsam("Caddyfile.zertifikat")
    text = (PROJECT_DIR / "deploy" / "Caddyfile.zertifikat").read_text(encoding="utf-8")
    assert 'tls "{$MELDI_TLS_CERT}" "{$MELDI_TLS_KEY}"' in text and "default_sni {$MELDI_HOST}" in text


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
            caddy_laeuft=True,  # Neustart nach Erneuerung: kein Absturz
            caddy_fehler=None, abgestuerzt=False, adresse=f"https://{NAME}/", host=NAME, token="t", zertifikat=stand,
            erneuerung_noetig=lambda: False, verbindung=Verbindung.DESEC, ca_root=None, proxy=None,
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
            zertifikat=None, erneuerung_noetig=lambda: False, verbindung=Verbindung.LOKAL, ca_root=None,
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
        ansicht.schliessen()  # bricht lego ab, das Fenster schließt nach dem Start-Thread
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
        zertifikat=None, erneuerung_noetig=lambda: False, verbindung=Verbindung.LOKAL, ca_root=v.ca_root(tmp_path),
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
