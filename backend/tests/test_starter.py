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
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest

from app import passwort
from app.config import PROJECT_DIR
from app.starter import farben
from app.starter import ordner as o
from app.starter import einstellungen
from app.starter import prozesse as p
from app.starter import serverstand
from app.starter.ordner import OrdnerArt, Startauftrag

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


def test_bekannter_einsatz_prueft_den_ordner_nicht(tmp_path):
    ordner = tmp_path / "weg"
    _lege_db_an(tmp_path, KENNUNG)
    o.merke_einsatz(tmp_path, KENNUNG, ordner, "Alt", None)
    info = o.bekannter_einsatz(tmp_path, KENNUNG)
    assert (info.bezeichnung, info.nachrichten, info.ordner, info.ordner_fehlt) == ("Brand", 7, ordner, False)
    assert o.bekannter_einsatz(tmp_path, "b" * 32) is None
    assert o.bekannter_einsatz(tmp_path, f"../einsaetze/{KENNUNG}") is None


def test_bekannte_einsaetze_fragt_nach_dem_ordner(tmp_path):
    da, weg = "a" * 32, "b" * 32
    for kennung in (da, weg):
        o.merke_einsatz(tmp_path, kennung, tmp_path / kennung, "Brand", None)
    gefragt = []

    def ordner_da(ordner: Path, kennung: str) -> bool:
        gefragt.append((ordner, kennung))
        return kennung == da

    einsaetze = o.bekannte_einsaetze(tmp_path, ordner_da)
    assert {e.kennung: e.ordner_fehlt for e in einsaetze} == {da: False, weg: True}
    assert sorted(gefragt) == [(tmp_path / da, da), (tmp_path / weg, weg)]


def test_mit_frist_gibt_eine_tote_nas_auf():
    frei = threading.Event()
    assert o.mit_frist(lambda: frei.wait(30), 0.05) is None
    frei.set()
    assert o.mit_frist(lambda: "da") == "da"


# --- Stand von `meldi server` ----------------------------------------------------------------------------------


def test_serverstand_schreiben_und_lesen(tmp_path):
    assert serverstand.lese(tmp_path) == serverstand.Serverstand(None, False)
    stand = serverstand.Serverstand(KENNUNG, True)
    serverstand.schreibe(tmp_path / "neu", stand)
    assert serverstand.lese(tmp_path / "neu") == stand
    assert [x.name for x in (tmp_path / "neu").iterdir()] == ["server.json"]


@pytest.mark.parametrize("inhalt", [
    "", "[]", "{}", '{"kennung": 5, "neu_aufbauen": false}', '{"kennung": "../x", "neu_aufbauen": false}',
])
def test_kaputter_serverstand_heisst_kein_einsatz(tmp_path, inhalt):
    (tmp_path / "server.json").write_text(inhalt, encoding="utf-8")
    assert serverstand.lese(tmp_path) == serverstand.Serverstand()


@pytest.mark.parametrize("wert", [None, ""])
def test_ohne_hauptordner(tmp_path, wert):
    einstellungen.schreibe_einstellung(tmp_path, hauptordner=wert)
    assert einstellungen.lade_hauptordner(tmp_path) is None


def test_hauptordner_muss_vollstaendig_sein(tmp_path):
    einstellungen.schreibe_einstellung(tmp_path, hauptordner=str(tmp_path / "nas"))
    assert einstellungen.lade_hauptordner(tmp_path) == tmp_path / "nas"
    for unbrauchbar in ("relativ/x", 5, ["x"]):
        einstellungen.schreibe_einstellung(tmp_path, hauptordner=unbrauchbar)
        with pytest.raises(einstellungen.EinstellungFehler, match="hauptordner"):
            einstellungen.lade_hauptordner(tmp_path)


def test_server_umgebung_erbt_die_verwaltung_nicht(tmp_path):
    geerbt = {"MELDI_VERWALTUNG": "true", "MELDI_VERWALTUNG_HINWEIS": "ordner_fehlt"}
    umgebung = p.server_umgebung(tmp_path, Startauftrag(KENNUNG, "Brand", tmp_path), geerbt)
    assert not geerbt.keys() & umgebung.keys()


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
    code = """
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


def test_dienste_starten_und_stoppen_den_server(tmp_path):
    d = p.Dienste(_befehl(tmp_path, LAEUFT), tmp_path / "logs")
    d.starten()
    try:
        assert d.server.laeuft and not d.abgestuerzt
        assert d.adresse == "http://localhost:8000/"  # ohne eingetragene Adresse nur am ELW-Rechner
    finally:
        d.stoppen(5)
    assert not d.server.laeuft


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
    d = p.Dienste(_befehl(tmp_path, code), tmp_path / "logs")
    d.starten()
    try:
        _warte_bis(lambda: not d.server.laeuft)
        assert d.abgestuerzt
        d.neu_starten()
        assert d.server.laeuft and not d.abgestuerzt
        vorher = d.server._prozess.pid
        d.neu_starten()  # läuft schon: kein zweiter Prozess
        assert d.server._prozess.pid == vorher
    finally:
        d.stoppen(5)
    assert not d.server.laeuft
    d.neu_starten()  # nach dem Beenden startet nichts mehr
    assert not d.server.laeuft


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


def test_token_nur_beim_server_und_adresse_wie_angezeigt(tmp_path, monkeypatch):
    monkeypatch.delenv("MELDI_STARTER_TOKEN", raising=False)
    d = p.dienste_fuer(tmp_path, Startauftrag(KENNUNG, "Brand", tmp_path / "nas"))
    assert len(d.token) >= 40
    assert d.server.befehl.umgebung["MELDI_STARTER_TOKEN"] == d.token
    assert "MELDI_STARTER_TOKEN" not in os.environ
    # ohne `adresse` in den Einstellungen keine Adresse, die auf Handys taugte
    assert d.server.befehl.umgebung["MELDI_ADRESSE"] == "" and d.server.befehl.umgebung["MELDI_ADRESSE_FEHLT"] == "true"
    assert d.adresse == "http://localhost:8000/"  # nur am ELW-Rechner erreichbar, solange es keine Adresse gibt
    assert p.dienste_fuer(tmp_path, Startauftrag(KENNUNG, "Brand", tmp_path / "nas")).token != d.token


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


def test_oeffnen_ziel_ist_immer_localhost():
    assert p.oeffnen_ziel(None) == "http://localhost:8000/"
    assert p.oeffnen_ziel("https://192.168.8.10/elw/#z=e") == "http://localhost:8000/elw/#z=e"
    assert p.oeffnen_ziel("https://meldi.beispiel.org/elw/#z=e") == "http://localhost:8000/elw/#z=e"
    assert p.oeffnen_ziel("https://192.168.8.10/elw/") == "http://localhost:8000/elw/"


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
            self.wfile.write(b'{"elw": "https://h/elw/#z=e"}')

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Antwort)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{server.server_port}/api/zugang/starter"
        assert p.zugang("geheim", url) == {"elw": "https://h/elw/#z=e"}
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
    from app.starter.proxy import EigenerProxy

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
            abgestuerzt=False,
            adresse="https://192.168.8.10/",
            token="t",
            proxy=EigenerProxy("https://192.168.8.10"),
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
        assert geoeffnet == ["http://localhost:8000/"]  # ohne Code bis zur ersten Antwort des Servers

        ansicht._zugang = {"melder": "https://192.168.8.10/melder/#z=m", "elw": "https://192.168.8.10/elw/#z=e"}
        ansicht._aktualisiere()
        assert einstellungen.QR_HINWEIS in [k.cget("text") for k in kinder if isinstance(k, ctk.CTkLabel)]  # Verweis auf »Zugang«
        oeffnen.invoke()
        assert geoeffnet[-1] == "http://localhost:8000/elw/#z=e"  # auch mit eingetragener Adresse
        assert ansicht.netz_var.get() == "Meldi lauscht auf 127.0.0.1:8000"
        assert _qr_bilder(ansicht.rahmen) == []  # die QR-Codes zeigt die ELW-Ansicht unter »Zugang«
        assert not [k for k in kinder if isinstance(k, ctk.CTkEntry) and "192.168.8.10" in k.get()]  # keine Adresse

        # Mit LAN-Lauschadresse wäre `http://<LAN-Adresse>` kein sicherer Kontext: Dann geht es über die HTTPS-Adresse.
        ansicht.dienste.proxy = EigenerProxy("https://meldi.beispiel.org", "192.168.8.10")
        ansicht._aktualisiere()
        assert ansicht.netz_var.get() == "Meldi lauscht auf 192.168.8.10:8000"
        oeffnen.invoke()
        assert geoeffnet[-1] == "https://meldi.beispiel.org/elw/#z=e"
    finally:
        root.destroy()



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
    basis = threading.active_count()
    ansicht = Fenster(root, tmp_path)
    # Den Hintergrund-Thread der Einsatzliste abwarten: Räumt er beim Zerstören des Fensters gerade auf, stürzt Tk ab.
    _warte_bis(lambda: root.update() or threading.active_count() <= basis)
    return root, ansicht, ctk


def test_betriebsansicht_zeigt_ladefehler_des_modells(tmp_path):
    from app.starter.proxy import EigenerProxy

    root, ansicht, _ = _fenster(tmp_path)
    try:
        ansicht.auftrag = Startauftrag(KENNUNG, "Brand", tmp_path / "ablage")
        ansicht.dienste = SimpleNamespace(
            server=SimpleNamespace(laeuft=True, exitcode=None, logdatei="server.log"), abgestuerzt=False,
            adresse="https://192.168.8.10/", token="t", proxy=EigenerProxy("https://192.168.8.10"),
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



def test_schliessen_waehrend_des_starts_wartet_auf_den_start_thread(tmp_path):
    root, ansicht, _ = _fenster(tmp_path)
    try:
        ansicht._startet = True
        ansicht.schliessen()  # das Fenster schließt erst, wenn der Start-Thread fertig ist
        assert ansicht._schliessen_nach_start and root.winfo_exists()
        assert ansicht.hinweis_var.get() == "Wird beendet..."
    finally:
        root.destroy()


# --- ELW-Passwort ---


def _passwort_eingeben(dialog, erste: str, zweite: str) -> None:
    for feld, wert in ((dialog.eingabe, erste), (dialog.wiederholung, zweite)):
        assert feld.cget("show") == "*"
        feld.delete(0, "end")
        feld.insert(0, wert)
    dialog.speichern_knopf.invoke()


def test_passwort_dialog_speichert_und_schliesst(tmp_path):
    root, ansicht, _ = _fenster(tmp_path)
    try:
        ansicht.passwort_knopf.invoke()
        dialog = ansicht.passwort_dialog
        _passwort_eingeben(dialog, "Löschzug-Geheim 2026", "Löschzug-Geheim 2026")
        assert not dialog.winfo_exists()
        assert passwort.pruefe(tmp_path, "Löschzug-Geheim 2026")
    finally:
        root.destroy()


def test_passwort_dialog_bleibt_bei_fehlern_offen(tmp_path, monkeypatch):
    passwort.setze(tmp_path, "Das alte Passwort")
    root, ansicht, _ = _fenster(tmp_path)
    try:
        ansicht.passwort_knopf.invoke()
        dialog = ansicht.passwort_dialog
        for erste, zweite, text in [
            ("Löschzug-Geheim 2026", "Löschzug-Geheim 2025", "Die Eingaben stimmen nicht überein."),
            ("zu kurz", "zu kurz", "Das ELW-Passwort braucht 12 bis 128 Zeichen."),
        ]:
            _passwort_eingeben(dialog, erste, zweite)
            assert dialog.winfo_exists() and dialog.fehler.cget("text") == text

        def gesperrt(*_):
            raise PermissionError("Zugriff verweigert")

        with monkeypatch.context() as m:
            m.setattr(passwort, "setze", gesperrt)
            _passwort_eingeben(dialog, "Löschzug-Geheim 2026", "Löschzug-Geheim 2026")
        assert dialog.winfo_exists() and "Zugriff verweigert" in dialog.fehler.cget("text")

        dialog.abbrechen_knopf.invoke()
        assert not dialog.winfo_exists()
        assert passwort.pruefe(tmp_path, "Das alte Passwort")
    finally:
        root.destroy()


def test_passwort_knopf_auch_in_der_betriebsansicht(tmp_path):
    from app.starter.proxy import EigenerProxy

    root, ansicht, _ = _fenster(tmp_path)
    try:
        ansicht.auftrag = Startauftrag(KENNUNG, "Brand", tmp_path / "ablage")
        ansicht.dienste = SimpleNamespace(
            server=SimpleNamespace(laeuft=True, exitcode=None, logdatei="server.log"), abgestuerzt=False,
            adresse="https://192.168.8.10/", token="t", proxy=EigenerProxy("https://192.168.8.10"),
        )
        ansicht.zeige_betrieb()
        ansicht._wird_beendet = True
        ansicht.passwort_knopf.invoke()
        _passwort_eingeben(ansicht.passwort_dialog, "Löschzug-Geheim 2026", "Löschzug-Geheim 2026")
        assert passwort.stand(tmp_path)
    finally:
        root.destroy()


# --- Adresse für Handys ---


def _start_vorbereiten(ansicht, monkeypatch, tmp_path, adresse: str):
    """Stellt den Start bis zur Ordneranalyse bereit. Gibt die Liste zurück, in die `_gestartet` das Ergebnis legt."""
    ansicht.ordner_var.set(str(tmp_path / "nas"))
    ansicht.adresse_eingabe.delete(0, "end")
    if adresse:
        ansicht.adresse_eingabe.insert(0, adresse)
    monkeypatch.setattr(o, "analysiere", lambda *a: None)
    monkeypatch.setattr(o, "vorbereiten", lambda *a: Startauftrag(KENNUNG, "Brand", tmp_path / "nas"))
    monkeypatch.setattr(p.Dienste, "starten", lambda self: None)  # kein echter Server
    monkeypatch.setattr(p.modelle, "gesamter_ram_mb", lambda: 32768)
    ansicht._zeige_analyse = lambda analyse: SimpleNamespace(erlaubt=True, rueckfrage=None)
    ansicht._modell_vor_start_klaeren = lambda: True
    ergebnisse: list = []
    ansicht._gestartet = ergebnisse.append
    return ergebnisse


def test_adressfeld_ist_mit_der_gespeicherten_adresse_vorbelegt(tmp_path):
    from app.starter.farben import MUTED
    from app.starter.fenster import ADRESSE_HINWEIS

    root, ansicht, ctk = _fenster(tmp_path)
    try:
        assert ansicht.adresse_eingabe.get() == ""  # ohne Datei leer, der Platzhalter zählt nicht als Eingabe
        assert ansicht.adresse_eingabe._placeholder_text_active  # und ist sichtbar
        assert ansicht.adresse_eingabe.cget("placeholder_text") == "https://meldi.beispiel.org"
        assert ansicht.adresse_eingabe.cget("height") == 40
        texte = [k.cget("text") for k in ansicht.rahmen.winfo_children() if isinstance(k, ctk.CTkLabel)]
        assert "Adresse für Handys" in texte
        assert ADRESSE_HINWEIS in texte and ADRESSE_HINWEIS.endswith("keine QR-Codes für die Handys.")
        hinweis = next(k for k in ansicht.rahmen.winfo_children() if isinstance(k, ctk.CTkLabel)
                       and k.cget("text") == ADRESSE_HINWEIS)
        assert hinweis.cget("text_color") == MUTED
        assert "Verbindung" not in texte
    finally:
        root.destroy()
    einstellungen.schreibe_einstellung(tmp_path, adresse="https://meldi.beispiel.org")
    root, ansicht, _ = _fenster(tmp_path)
    try:
        assert ansicht.adresse_eingabe.get() == "https://meldi.beispiel.org"
        assert not ansicht.adresse_eingabe._placeholder_text_active
    finally:
        root.destroy()


@pytest.mark.parametrize("adresse", ["ftp://x", "https://x/pfad", "https://a@b"])
def test_ungueltige_adresse_bricht_vor_dem_anlegen_eines_einsatzes_ab(tmp_path, monkeypatch, adresse):
    einstellungen.schreibe_einstellung(tmp_path, adresse="https://meldi.beispiel.org", port=9000)
    vorher = (tmp_path / "einstellungen.json").read_bytes()
    root, ansicht, _ = _fenster(tmp_path)
    try:
        _start_vorbereiten(ansicht, monkeypatch, tmp_path, adresse)
        monkeypatch.setattr(o, "analysiere", lambda *a: pytest.fail("Ordner analysiert trotz ungültiger Adresse"))
        monkeypatch.setattr(o, "vorbereiten", lambda *a: pytest.fail("Einsatz angelegt trotz ungültiger Adresse"))
        meldungen = []
        monkeypatch.setattr("tkinter.messagebox.showerror", lambda titel, text, **kw: meldungen.append(text))
        ansicht._starten_klick()
        assert len(meldungen) == 1 and meldungen[0].startswith("adresse: Erwartet wird eine Adresse wie ")
        assert not ansicht._startet and (tmp_path / "einstellungen.json").read_bytes() == vorher
        assert not (tmp_path / "einsaetze").exists()
    finally:
        root.destroy()


def test_gueltige_adresse_wird_gespeichert_und_kommt_beim_server_an(tmp_path, monkeypatch):
    einstellungen.schreibe_einstellung(tmp_path, port=9000, adresse="https://alt.beispiel.org")
    root, ansicht, _ = _fenster(tmp_path)
    try:
        ergebnisse = _start_vorbereiten(ansicht, monkeypatch, tmp_path, " https://meldi.beispiel.org/ ")
        ansicht._starten_klick()
        _warte_bis(lambda: root.update() or ergebnisse)
        _, dienste = ergebnisse[0]
        gespeichert = json.loads((tmp_path / "einstellungen.json").read_text(encoding="utf-8"))
        assert gespeichert == {"port": 9000, "adresse": "https://meldi.beispiel.org"}  # andere Schlüssel bleiben
        umgebung = dienste.server.befehl.umgebung
        assert umgebung["MELDI_ADRESSE"] == "https://meldi.beispiel.org" and "MELDI_ADRESSE_FEHLT" not in umgebung
        assert dienste.server.befehl.kommando[dienste.server.befehl.kommando.index("--port") + 1] == "9000"
    finally:
        ansicht._wird_beendet = True
        root.destroy()


def test_leeres_adressfeld_startet_und_zeigt_hinweis_und_qr_fehlt(tmp_path, monkeypatch):
    from app.starter import farben
    from app.starter.proxy import ADRESSE_FEHLT, QR_FEHLT

    einstellungen.schreibe_einstellung(tmp_path, adresse="https://alt.beispiel.org")
    root, ansicht, _ = _fenster(tmp_path)
    try:
        ergebnisse = _start_vorbereiten(ansicht, monkeypatch, tmp_path, "")
        ansicht._starten_klick()
        _warte_bis(lambda: root.update() or ergebnisse)
        ansicht.auftrag, ansicht.dienste = ergebnisse[0]
        assert json.loads((tmp_path / "einstellungen.json").read_text(encoding="utf-8"))["adresse"] == ""
        assert ansicht.dienste.server.befehl.umgebung["MELDI_ADRESSE_FEHLT"] == "true"
        ansicht.zeige_betrieb()
        ansicht._wird_beendet = True
        ansicht._aktualisiere()
        assert ansicht.hinweis.cget("text") == ADRESSE_FEHLT and ansicht.hinweis.winfo_manager() == "grid"
        assert ansicht._netz_feld.cget("text_color") == farben.WARN
        assert QR_FEHLT in _labels(ansicht) and einstellungen.QR_HINWEIS not in _labels(ansicht)
    finally:
        ansicht._wird_beendet = True
        root.destroy()


def test_adresse_nicht_speicherbar_bricht_den_start_ab(tmp_path, monkeypatch):
    root, ansicht, _ = _fenster(tmp_path)
    try:
        _start_vorbereiten(ansicht, monkeypatch, tmp_path, "https://meldi.beispiel.org")

        def voll(*a, **kw):
            raise OSError("Datenträger voll")

        gemeldet = []
        monkeypatch.setattr(einstellungen, "schreibe_einstellung", voll)
        monkeypatch.setattr(o, "vorbereiten", lambda *a: pytest.fail("Einsatz angelegt trotz Fehler"))
        monkeypatch.setattr("tkinter.messagebox.showerror", lambda titel, text, **kw: gemeldet.append(text))
        ansicht._starten_klick()
        _warte_bis(lambda: root.update() or gemeldet)
        assert "konnte nicht gespeichert werden" in str(gemeldet[0]) and "Datenträger voll" in str(gemeldet[0])
        assert ansicht.start_knopf.cget("state") == "normal"  # der Start lässt sich wiederholen
    finally:
        ansicht._wird_beendet = True
        root.destroy()


def _betrieb(tmp_path, **felder):
    """Betriebsansicht mit dem Server hinter einem Reverse Proxy, standardmäßig mit Adresse (`proxy=EigenerProxy()` ohne)."""
    from app.starter.proxy import EigenerProxy

    root, ansicht, ctk = _fenster(tmp_path)
    ansicht.auftrag = Startauftrag(KENNUNG, "Brand", tmp_path / "ablage")
    angaben = dict(
        server=SimpleNamespace(laeuft=True, exitcode=None, logdatei="server.log"), abgestuerzt=False,
        adresse="https://meldi.beispiel.org/", token="t", proxy=EigenerProxy("https://meldi.beispiel.org"),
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
    root, ansicht = _betrieb(tmp_path, proxy=proxy, adresse=f"{proxy.adresse}/")
    try:
        ansicht._aktualisiere()
        assert ansicht.netz_var.get() == "Meldi lauscht auf 192.168.8.10:9000"
        assert ansicht.hinweis.cget("text") == "\n".join(proxy.hinweise) and ansicht.hinweis.winfo_manager() == "grid"
        assert "unverschlüsselt" in ansicht.hinweis.cget("text") and ansicht.warnung.cget("text") == ""
        assert einstellungen.QR_HINWEIS in _labels(ansicht)  # die Adresse ist da, die QR-Codes gibt es unter »Zugang«
        root.update_idletasks()
        from app.starter import fenster

        # Die beiden Hinweise passen in das Fenster, sonst rutschen die Knöpfe heraus.
        assert ansicht.rahmen.winfo_reqheight() <= int(fenster._GROESSE_BETRIEB.split("x")[1])
    finally:
        root.destroy()


def test_betriebsansicht_mit_eigenem_proxy_ohne_adresse_hat_hinweis_und_keinen_qr_verweis(tmp_path):
    from app.starter.proxy import ADRESSE_FEHLT, QR_FEHLT, EigenerProxy

    root, ansicht = _betrieb(tmp_path, proxy=EigenerProxy(), adresse="http://localhost:8000/")
    try:
        ansicht._aktualisiere()
        assert ansicht.hinweis.cget("text") == ADRESSE_FEHLT and ansicht.warnung.cget("text") == ""
        assert QR_FEHLT in _labels(ansicht) and einstellungen.QR_HINWEIS not in _labels(ansicht)
        assert ansicht.netz_var.get() == "Meldi lauscht auf 127.0.0.1:8000"
        ansicht.dienste.proxy = EigenerProxy("https://meldi.beispiel.org")
        ansicht._aktualisiere()
        assert ansicht.hinweis.winfo_manager() == ""  # der gelbe Hinweis verschwindet mit der Adresse
    finally:
        root.destroy()


def test_betriebsansicht_mit_allen_hinweisen_passt_ins_fenster(tmp_path):
    from app.starter import fenster
    from app.starter.proxy import EigenerProxy

    proxy = EigenerProxy("", "192.168.8.10", 9000, ("192.168.8.2",))  # kein Loopback, keine Adresse: drei Hinweise
    root, ansicht = _betrieb(tmp_path, proxy=proxy, adresse=proxy.lokale_adresse)
    try:
        ansicht._aktualisiere()
        assert len(proxy.hinweise) == 3 and ansicht.hinweis.cget("text") == "\n".join(proxy.hinweise)
        root.update_idletasks()
        assert ansicht.rahmen.winfo_reqheight() <= int(fenster._GROESSE_BETRIEB.split("x")[1])
    finally:
        root.destroy()


def test_unbrauchbare_proxy_einstellung_bricht_ab_bevor_ein_einsatz_angelegt_wird(tmp_path, monkeypatch):
    from app.starter.proxy import ProxyFehler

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
