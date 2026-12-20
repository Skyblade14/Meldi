"""Modellwahl und Download im Startfenster: Logik aus `starter/modelle.py` und die Anzeige im Fenster. Keine Netzzugriffe,
keine echten Modelle."""

import hashlib
import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.config import Settings
from app.starter import farben, modelle
from app.starter import prozesse as p
from app.starter.modelle import Zustand
from app.starter.ordner import Startauftrag
from app.starter.verbindung import Verbindung
from app.stt import katalog
from app.stt.base import Faehigkeiten

INHALT = b"gewichte" * 50
KENNUNG = "a" * 32


def _fake(kennung="fake-modell", repo="test/fake", ram_mb=2_000):
    return katalog.Modell(
        kennung=kennung, anzeigename="Fake-Modell", beschreibung="Zum Testen.", engine="cohere", repo=repo,
        revision="b" * 40, sha256={"model.safetensors": hashlib.sha256(INHALT).hexdigest()}, download_mb=900,
        ram_mb=ram_mb, faehigkeiten=Faehigkeiten(prompt=False, hotwords=False, segmente=False),
        allow_patterns=("config.json", "model.safetensors"),
    )


@pytest.fixture
def fake(monkeypatch):
    modell = _fake()
    monkeypatch.setattr(katalog, "KATALOG", (*katalog.KATALOG, modell))
    return modell


def _lege_ab(models_dir: Path, modell, inhalt=INHALT) -> None:
    snapshot = models_dir / ("models--" + modell.repo.replace("/", "--")) / "snapshots" / modell.revision
    snapshot.mkdir(parents=True)
    (snapshot / "config.json").write_bytes(b"{}")
    (snapshot / "model.safetensors").write_bytes(inhalt)


# --- Wahl ------------------------------------------------------------------------------------------------------


def test_vorgabe_ist_nano_in_katalog_und_einstellungen():
    assert katalog.VORGABE == "cohere-2-nano" == Settings(_env_file=None).stt_modell


def test_ohne_gespeicherte_wahl_gilt_die_vorgabe(tmp_path):
    assert modelle.lade_wahl(tmp_path) == katalog.VORGABE


def test_wahl_speichern_und_lesen_laesst_andere_schluessel_stehen(tmp_path):
    (tmp_path / "einstellungen.json").write_text(json.dumps({"verbindung": "desec", "adresse": "x"}), encoding="utf-8")
    modelle.speichere_wahl(tmp_path, "whisper-turbo")
    assert modelle.lade_wahl(tmp_path) == "whisper-turbo"
    daten = json.loads((tmp_path / "einstellungen.json").read_text(encoding="utf-8"))
    assert daten == {"verbindung": "desec", "adresse": "x", "modell": "whisper-turbo"}
    assert not list(tmp_path.glob(".einstellungen.json.*"))  # atomar geschrieben, kein Rest


@pytest.mark.parametrize("inhalt", ['{"modell": "gibt-es-nicht"}', '{"modell": 3}', "{kaputt", "[]", '{"modell": null}'])
def test_unbekannte_oder_kaputte_wahl_ergibt_die_vorgabe(tmp_path, inhalt):
    (tmp_path / "einstellungen.json").write_text(inhalt, encoding="utf-8")
    assert modelle.lade_wahl(tmp_path) == katalog.VORGABE


def test_unbekannte_kennung_wird_nicht_gespeichert(tmp_path):
    with pytest.raises(ValueError):
        modelle.speichere_wahl(tmp_path, "gibt-es-nicht")
    assert not (tmp_path / "einstellungen.json").exists()


def test_auswahl_namen_nennen_jedes_katalogmodell():
    assert list(modelle.auswahl_namen().values()) == [m.kennung for m in katalog.KATALOG]
    assert modelle.auswahl_namen()["Cohere Transcribe 2.0 Nano"] == "cohere-2-nano"


# --- Zustand ---------------------------------------------------------------------------------------------------


def test_zustand_fehlt_ohne_dateien(tmp_path, fake):
    assert modelle.zustand(tmp_path, fake.kennung) is Zustand.FEHLT
    assert modelle.zustand(tmp_path, "gibt-es-nicht") is Zustand.FEHLT


def test_zustand_vorhanden_mit_passender_pruefsumme(tmp_path, fake):
    _lege_ab(tmp_path, fake)
    assert modelle.zustand(tmp_path, fake.kennung) is Zustand.VORHANDEN
    assert modelle.liegt_da(tmp_path, fake.kennung)


def test_zustand_kaputt_wenn_die_pruefsumme_nicht_passt(tmp_path, fake):
    _lege_ab(tmp_path, fake, inhalt=b"anderes")
    assert modelle.liegt_da(tmp_path, fake.kennung)  # die schnelle Prüfung sieht es nicht
    assert modelle.zustand(tmp_path, fake.kennung) is Zustand.KAPUTT


def test_zustand_fehlt_bei_unvollstaendigem_snapshot(tmp_path, fake):
    _lege_ab(tmp_path, fake)
    (tmp_path / "models--test--fake" / "snapshots" / fake.revision / "config.json").unlink()
    assert modelle.zustand(tmp_path, fake.kennung) is Zustand.FEHLT


def test_loesche_raeumt_ein_kaputtes_modell_weg(tmp_path, fake):
    _lege_ab(tmp_path, fake, inhalt=b"anderes")
    modelle.loesche(tmp_path, fake.kennung)
    assert modelle.zustand(tmp_path, fake.kennung) is Zustand.FEHLT


def test_zustandstexte():
    assert modelle.zustand_text(Zustand.VORHANDEN) == "vorhanden"
    assert modelle.zustand_text(Zustand.FEHLT) == "nicht geladen"
    assert modelle.zustand_text(Zustand.KAPUTT).startswith("beschädigt")
    assert modelle.zustand_text(None) == "wird geprüft..."
    assert modelle.zustand_text(Zustand.FEHLT, 42, laedt=True) == "wird geladen... 42 %"
    assert modelle.zustand_text(Zustand.FEHLT, None, laedt=True) == "wird geladen..."


def test_beschreibung_nennt_download_und_arbeitsspeicher():
    text = modelle.beschreibung("cohere-2-nano")
    assert "Download 0,9 GB" in text and "Arbeitsspeicher etwa 2,0 GB" in text


def test_alle_texte_aus_dem_katalog_sind_latin1():
    for kennung in modelle.auswahl_namen().values():
        for text in (modelle.beschreibung(kennung), modelle.modell_von(kennung).anzeigename):
            assert all(ord(z) <= 0xFF for z in text), text
    for zustand in (None, *Zustand):
        assert all(ord(z) <= 0xFF for z in modelle.zustand_text(zustand, 5, laedt=zustand is None))
    assert all(ord(z) <= 0xFF for z in modelle.ram_hinweis("cohere-2", 4096))


# --- Fortschritt und Kindprozess -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("zeile", "erwartet"),
    [("FORTSCHRITT 0", 0), ("FORTSCHRITT 42\n", 42), ("FORTSCHRITT 100", 100), ("  FORTSCHRITT 7  ", 7),
     ("FORTSCHRITT 250", 100), ("FORTSCHRITT -3", 0), ("FORTSCHRITT x", None), ("FORTSCHRITT", None),
     ("Fehler: nichts", None), ("", None)],
)
def test_fortschritt_parsen(zeile, erwartet):
    assert modelle.fortschritt(zeile) == erwartet


def test_ladebefehl_nutzt_den_interpreter_und_die_cli():
    assert modelle.ladebefehl("cohere-2-nano", "/venv/python") == [
        "/venv/python", "-m", "app.cli", "modell", "laden", "cohere-2-nano"
    ]
    assert modelle.ladebefehl("x")[0] == sys.executable


def test_ladeumgebung_ohne_offline_ohne_telemetrie_ohne_desec_token(tmp_path):
    u = modelle.ladeumgebung(tmp_path, {"HF_HUB_OFFLINE": "1", "DESEC_TOKEN": "geheim", "PATH": "x"})
    assert "HF_HUB_OFFLINE" not in u and "DESEC_TOKEN" not in u and u["PATH"] == "x"
    assert u["HF_HUB_DISABLE_TELEMETRY"] == "1" and u["MELDI_STT_MODEL_DIR"] == str(tmp_path / "models")


def _vorgang(code: str) -> modelle.Ladevorgang:
    v = modelle.Ladevorgang([sys.executable, "-c", code], modelle.ladeumgebung(Path("."), {}), cwd=Path("."))
    v.starte()
    return v


def test_ladevorgang_liest_den_fortschritt_und_endet_erfolgreich():
    v = _vorgang("print('FORTSCHRITT 10', flush=True); print('FORTSCHRITT 100', flush=True)")
    assert v.beendet.wait(30)
    assert v.prozent == 100 and v.erfolgreich and not v.laeuft


def test_ladevorgang_fehler_nennt_die_letzte_zeile():
    v = _vorgang("import sys; print('FORTSCHRITT 5', flush=True); sys.exit('Fehler: Platte voll')")
    assert v.beendet.wait(30)
    assert not v.erfolgreich and v.exitcode == 1 and v.prozent == 5
    assert v.fehlermeldung == "Fehler: Platte voll"


def test_ladevorgang_ohne_ausgabe_meldet_den_code():
    v = _vorgang("import sys; sys.exit(0 if False else 3)")
    assert v.beendet.wait(30)
    assert v.exitcode == 3 and "Code 3" in v.fehlermeldung


def test_ladevorgang_abbrechen_beendet_den_prozess():
    v = _vorgang("import time; print('FORTSCHRITT 1', flush=True); time.sleep(60)")
    deadline = time.monotonic() + 30
    while v.prozent is None and time.monotonic() < deadline:
        pass  # wartet auf die erste Zeile
    assert v.laeuft
    v.abbrechen()
    assert v.beendet.wait(30)
    assert v.abgebrochen and not v.erfolgreich


# --- Arbeitsspeicher -------------------------------------------------------------------------------------------


def test_ram_hinweis_unter_modell_plus_reserve():
    # cohere-2: 8600 MB Modell + 4096 MB Reserve
    assert modelle.ram_hinweis("cohere-2", 8600 + 4096 - 1) is not None
    assert modelle.ram_hinweis("cohere-2", 8600 + 4096) is None
    hinweis = modelle.ram_hinweis("cohere-2", 8 * 1024)
    assert "8,4 GB" in hinweis and "8,0 GB" in hinweis


def test_ram_hinweis_nie_ohne_ermittlung_oder_ohne_modell():
    assert modelle.ram_hinweis("cohere-2", None) is None
    assert modelle.ram_hinweis("gibt-es-nicht", 1) is None


def test_gesamter_ram_ist_eine_plausible_zahl():
    ram = modelle.gesamter_ram_mb()
    assert ram is None or ram > 256


def test_gesamter_ram_schlaegt_die_ermittlung_fehl_gibt_es_none(monkeypatch):
    monkeypatch.setattr(modelle, "WINDOWS", False)

    def kaputt(_):
        raise OSError

    monkeypatch.setattr(modelle.os, "sysconf", kaputt, raising=False)
    assert modelle.gesamter_ram_mb() is None


# --- Server-Umgebung -------------------------------------------------------------------------------------------


def test_server_umgebung_setzt_die_gewaehlte_kennung_und_bleibt_offline(tmp_path):
    auftrag = Startauftrag(KENNUNG, "Brand", tmp_path / "nas")
    assert p.server_umgebung(tmp_path, auftrag, {})["MELDI_STT_MODELL"] == katalog.VORGABE
    modelle.speichere_wahl(tmp_path, "cohere-2")
    u = p.server_umgebung(tmp_path, auftrag, {"MELDI_STT_MODELL": "von-aussen"})
    assert u["MELDI_STT_MODELL"] == "cohere-2"
    assert u["HF_HUB_OFFLINE"] == "1" and u["HF_HUB_DISABLE_TELEMETRY"] == "1"


# --- Anzeigename (Health, Technik) -----------------------------------------------------------------------------


def test_anzeigename_fuer_die_namen_der_engines():
    nano = katalog.finde("cohere-2-nano")
    assert katalog.anzeigename_fuer(f"{nano.repo}@{nano.revision[:12]}") == nano.anzeigename
    assert katalog.anzeigename_fuer("large-v3-turbo") == "Whisper large-v3-turbo"  # bisheriger Name
    assert katalog.anzeigename_fuer("mobiuslabsgmbh/faster-whisper-large-v3-turbo") == "Whisper large-v3-turbo"
    assert katalog.anzeigename_fuer("/eigener/pfad") is None


def test_health_und_technik_zeigen_den_anzeigenamen_statt_des_hub_namens(app, stt, elw, viel_platz):
    from fastapi.testclient import TestClient

    nano = katalog.finde("cohere-2-nano")
    stt.model_name = f"{nano.repo}@{nano.revision[:12]}"
    with TestClient(app) as c:
        assert c.get("/api/health").json()["stt_modell"] == "Cohere Transcribe 2.0 Nano"
    assert elw.get("/api/technik").json()["spracherkennung"]["modell"] == "Cohere Transcribe 2.0 Nano"


def test_download_model_ohne_argument_meldet_fehlendes_extra_ohne_traceback(tmp_path, monkeypatch):
    from app import cli
    from app.config import get_settings
    from app.stt import laden

    monkeypatch.setenv("MELDI_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("MELDI_STT_MODELL", raising=False)
    monkeypatch.delenv("MELDI_STT_MODEL", raising=False)
    monkeypatch.setattr(laden, "EXTRA_PAKETE", {"cohere": ("gibt_es_nicht_xyz",)})  # unabhängig vom Entwicklungsrechner
    get_settings.cache_clear()
    try:
        with pytest.raises(SystemExit) as exc:
            cli.main(["download-model"])
    finally:
        get_settings.cache_clear()
    assert "--extra cohere" in str(exc.value.code)


# --- Anzeige im Startfenster -----------------------------------------------------------------------------------


def _fenster(tmp_path):
    tk = pytest.importorskip("tkinter")
    ctk = pytest.importorskip("customtkinter")
    from app.starter.fenster import Fenster

    farben.anwenden()
    try:
        root = ctk.CTk()
    except tk.TclError:
        pytest.skip("kein Display")
    root.withdraw()
    return root, Fenster(root, tmp_path)


def _warte(root, bedingung) -> None:
    ende = time.monotonic() + 30
    while not bedingung():
        assert time.monotonic() < ende, "Bedingung nicht eingetreten"
        root.update()


def test_startseite_zeigt_nano_und_dass_er_fehlt(tmp_path):
    root, ansicht = _fenster(tmp_path)
    try:
        assert ansicht.modell_menue.get() == "Cohere Transcribe 2.0 Nano"
        _warte(root, lambda: ansicht._modell_zustand is not None)
        assert "Zustand: nicht geladen" in ansicht.modell_var.get()
        assert ansicht.modell_knopf.winfo_manager() == "grid" and ansicht.modell_knopf.cget("text") == "Herunterladen"
    finally:
        root.destroy()


def test_startseite_blendet_den_knopf_aus_wenn_das_modell_da_ist(tmp_path, monkeypatch):
    monkeypatch.setattr(modelle, "zustand", lambda *_: Zustand.VORHANDEN)
    root, ansicht = _fenster(tmp_path)
    try:
        _warte(root, lambda: ansicht._modell_zustand is not None)
        assert "Zustand: vorhanden" in ansicht.modell_var.get()
        assert ansicht.modell_knopf.winfo_manager() == ""
    finally:
        root.destroy()


def test_modellwahl_im_fenster_wird_gespeichert_und_gemerkt(tmp_path):
    root, ansicht = _fenster(tmp_path)
    try:
        ansicht.modell_menue.set("Whisper large-v3-turbo")
        ansicht._modell_gewaehlt()
        assert modelle.lade_wahl(tmp_path) == "whisper-turbo"
    finally:
        root.destroy()
    root, ansicht = _fenster(tmp_path)
    try:
        assert ansicht.modell_menue.get() == "Whisper large-v3-turbo"
    finally:
        root.destroy()


def test_zu_wenig_ram_zeigt_gelben_hinweis_und_sperrt_die_wahl_nicht(tmp_path, monkeypatch):
    monkeypatch.setattr(modelle, "gesamter_ram_mb", lambda: 8 * 1024)
    root, ansicht = _fenster(tmp_path)
    try:
        ansicht.modell_menue.set("Cohere Transcribe 2.0")
        ansicht._modell_gewaehlt()
        assert "Achtung" in ansicht.modell_ram.cget("text") and ansicht.modell_ram.winfo_manager() == "grid"
        assert ansicht.modell_menue.cget("state") == "normal"
        ansicht.modell_menue.set("Cohere Transcribe 2.0 Nano")
        ansicht._modell_gewaehlt()
        assert ansicht.modell_ram.winfo_manager() == ""
    finally:
        root.destroy()


def test_start_mit_fehlendem_modell_fragt_nach(tmp_path, monkeypatch):
    from app.starter import fenster

    root, ansicht = _fenster(tmp_path)
    try:
        _warte(root, lambda: ansicht._modell_zustand is not None)
        fragen = []
        monkeypatch.setattr(fenster.messagebox, "askyesno", lambda titel, text, **kw: fragen.append(text) or False)
        assert ansicht._modell_vor_start_klaeren() is False
        assert "Ohne Spracherkennung starten?" in fragen[0] and "nicht geladen" in fragen[0]
        monkeypatch.setattr(fenster.messagebox, "askyesno", lambda *a, **kw: True)
        assert ansicht._modell_vor_start_klaeren() is True
    finally:
        root.destroy()


def test_start_mit_fehlendem_modell_bietet_vorhandenes_whisper_an(tmp_path, monkeypatch):
    from app.starter import fenster

    root, ansicht = _fenster(tmp_path)
    try:
        _warte(root, lambda: ansicht._modell_zustand is not None)
        monkeypatch.setattr(modelle, "liegt_da", lambda _ordner, kennung: kennung == "whisper-turbo")
        antworten = iter([None, False, True])
        texte = []
        monkeypatch.setattr(fenster.messagebox, "askyesnocancel", lambda t, text, **kw: texte.append(text) or next(antworten))
        assert ansicht._modell_vor_start_klaeren() is False  # Abbrechen
        assert "Whisper large-v3-turbo ist vorhanden" in texte[0]
        assert ansicht._modell_vor_start_klaeren() is True  # Nein: ohne Spracherkennung
        assert modelle.lade_wahl(tmp_path) == katalog.VORGABE
        assert ansicht._modell_vor_start_klaeren() is True  # Ja: mit Whisper
        assert modelle.lade_wahl(tmp_path) == "whisper-turbo"
    finally:
        root.destroy()


def test_vorhandenes_modell_startet_ohne_rueckfrage(tmp_path, monkeypatch):
    from app.starter import fenster

    monkeypatch.setattr(modelle, "zustand", lambda *_: Zustand.VORHANDEN)
    root, ansicht = _fenster(tmp_path)
    try:
        _warte(root, lambda: ansicht._modell_zustand is not None)

        def nie(*_a, **_kw):
            raise AssertionError("keine Rückfrage")

        monkeypatch.setattr(fenster.messagebox, "askyesno", nie)
        monkeypatch.setattr(fenster.messagebox, "askyesnocancel", nie)
        assert ansicht._modell_vor_start_klaeren() is True
    finally:
        root.destroy()


def test_download_zeigt_fortschritt_und_prueft_danach_neu(tmp_path, monkeypatch, fake):
    monkeypatch.setattr(modelle, "ladebefehl", lambda *_: [
        sys.executable, "-c", "print('FORTSCHRITT 42', flush=True); import time; time.sleep(60)"
    ])
    root, ansicht = _fenster(tmp_path)
    try:
        _warte(root, lambda: ansicht._modell_zustand is not None)
        ansicht._modell_knopf_klick()
        _warte(root, lambda: ansicht._ladevorgang is not None and ansicht._ladevorgang.prozent == 42)
        ansicht._zeige_modell()
        assert "wird geladen... 42 %" in ansicht.modell_var.get()
        assert ansicht.modell_knopf.cget("text") == "Abbrechen" and ansicht.modell_menue.cget("state") == "disabled"
        ansicht._modell_knopf_klick()  # Abbrechen
        _warte(root, lambda: ansicht._ladevorgang is None)
        _warte(root, lambda: ansicht._modell_zustand is not None)
        assert ansicht.modell_knopf.cget("text") == "Herunterladen" and ansicht.modell_menue.cget("state") == "normal"
    finally:
        root.destroy()


def test_betriebsansicht_nennt_den_modellnamen(tmp_path):
    root, ansicht = _fenster(tmp_path)
    try:
        ansicht.auftrag = Startauftrag(KENNUNG, "Brand", tmp_path / "ablage")
        ansicht.dienste = SimpleNamespace(
            server=SimpleNamespace(laeuft=True, exitcode=None, logdatei="server.log"), caddy=None, caddy_fehler=None,
            caddy_laeuft=False, abgestuerzt=False, adresse="https://192.168.8.10/", host="192.168.8.10", token="t",
            zertifikat=None, erneuerung_noetig=lambda: False, verbindung=Verbindung.LOKAL, ca_root=None, proxy=None,
        )
        ansicht.zeige_betrieb()
        ansicht._wird_beendet = True
        ansicht._health = {"ok": True, "stt_bereit": True, "stt_fehler": False, "stt_modell": "Cohere Transcribe 2.0 Nano"}
        ansicht._aktualisiere()
        assert ansicht.stt_var.get() == "bereit (Cohere Transcribe 2.0 Nano)"
        # Betrieb: keine Auswahl mehr
        assert not hasattr(ansicht, "modell_menue") or not ansicht.modell_menue.winfo_exists()
    finally:
        root.destroy()
