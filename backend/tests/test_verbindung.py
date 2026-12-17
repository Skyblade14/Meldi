"""Verbindungsart, lokale CA im Datenordner und die Anzeige dazu (Startfenster ohne Tk)."""

import hashlib
import json
import os
import shutil
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from app.config import PROJECT_DIR
from app.starter import prozesse as p
from app.starter import verbindung as v
from app.starter import zertifikat as z
from app.starter.ordner import Startauftrag
from app.starter.verbindung import Verbindung

KENNUNG = "a" * 32
NAME = "meldi.beispiel.dedyn.io"
CADDY = shutil.which("caddy")


def _zertifikat_json(data_dir: Path, **daten) -> Path:
    pfad = data_dir / "zertifikat.json"
    pfad.write_text(json.dumps({"namen": [NAME], "desec_token": "geheim-Token_4711!"} | daten), encoding="utf-8")
    return pfad


def _root_pem() -> bytes:
    """Ein selbst signiertes Zertifikat, zur Laufzeit erzeugt: Zertifikatsdateien dürfen nicht ins Repository."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    schluessel = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Meldi Test Root")])
    jetzt = datetime.now(UTC)
    zertifikat = (
        x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(schluessel.public_key())
        .serial_number(x509.random_serial_number()).not_valid_before(jetzt - timedelta(hours=1))
        .not_valid_after(jetzt + timedelta(days=30)).sign(schluessel, hashes.SHA256())
    )
    return zertifikat.public_bytes(serialization.Encoding.PEM)


def _alte_ca(ort: Path, dateien=v.CA_DATEIEN) -> Path:
    """Eine CA wie von Caddy angelegt, `ort` entspricht `~/.local/share/caddy`."""
    ordner = ort / "pki" / "authorities" / "local"
    ordner.mkdir(parents=True)
    for name in dateien:
        (ordner / name).write_bytes(_root_pem() if name == "root.crt" else f"inhalt von {name}".encode())
    return ordner


# --- Wahl ---


def test_vorgabe_folgt_der_zertifikat_json(tmp_path):
    assert v.vorgabe(tmp_path) is Verbindung.LOKAL
    assert v.wirksam(tmp_path) is Verbindung.LOKAL
    _zertifikat_json(tmp_path)
    assert v.vorgabe(tmp_path) is Verbindung.DESEC
    assert v.wirksam(tmp_path) is Verbindung.DESEC


def test_wahl_speichern_und_laden(tmp_path):
    assert v.lade_wahl(tmp_path) is None
    _zertifikat_json(tmp_path)
    v.speichere_wahl(tmp_path, Verbindung.LOKAL)
    assert json.loads((tmp_path / "einstellungen.json").read_text(encoding="utf-8")) == {"verbindung": "lokal"}
    assert v.lade_wahl(tmp_path) is Verbindung.LOKAL
    assert v.wirksam(tmp_path) is Verbindung.LOKAL  # gegen die Vorgabe desec
    v.speichere_wahl(tmp_path, Verbindung.DESEC)
    assert v.wirksam(tmp_path) is Verbindung.DESEC
    assert [d.name for d in tmp_path.iterdir() if d.name.endswith(".tmp")] == []


def test_speichern_legt_den_datenordner_an(tmp_path):
    v.speichere_wahl(tmp_path / "neu", Verbindung.LOKAL)
    assert v.lade_wahl(tmp_path / "neu") is Verbindung.LOKAL


@pytest.mark.parametrize("inhalt", [
    b"", b"kein json", b"[]", b'{"verbindung": 5}', b'{"verbindung": "wlan"}', b'{"andere": "lokal"}', b"\xff\xfe\x00",
])
def test_kaputte_einstellungen_geben_die_vorgabe(tmp_path, inhalt):
    (tmp_path / "einstellungen.json").write_bytes(inhalt)
    assert v.lade_wahl(tmp_path) is None
    assert v.wirksam(tmp_path) is Verbindung.LOKAL
    _zertifikat_json(tmp_path)
    assert v.wirksam(tmp_path) is Verbindung.DESEC


def test_gespeichert_desec_ohne_zertifikat_json_startet_lokal(tmp_path):
    v.speichere_wahl(tmp_path, Verbindung.DESEC)
    assert v.wirksam(tmp_path) is Verbindung.LOKAL
    assert v.wirksam(tmp_path, Verbindung.DESEC) is Verbindung.LOKAL
    assert v.desec_sperre(tmp_path) == "deSEC nicht eingerichtet, siehe Betriebsanleitung"


def test_desec_mit_fehlerhafter_zertifikat_json_ist_gesperrt_mit_dem_fehlertext(tmp_path):
    _zertifikat_json(tmp_path, desec_token="")
    sperre = v.desec_sperre(tmp_path)
    assert sperre and "desec_token" in sperre
    assert "geheim" not in sperre
    assert v.wirksam(tmp_path) is Verbindung.LOKAL  # Vorgabe desec wegen der Datei, aber unbrauchbar
    auswahl = v.auswahl(tmp_path)
    assert auswahl.gewaehlt is Verbindung.LOKAL and auswahl.desec_gesperrt == sperre
    assert sperre in v.erklaerung(Verbindung.LOKAL, sperre)


def test_desec_mit_brauchbarer_zertifikat_json_ist_waehlbar(tmp_path):
    _zertifikat_json(tmp_path)
    assert v.desec_sperre(tmp_path) is None
    assert v.erklaerung(Verbindung.DESEC) == v.ERKLAERUNG["desec"]
    assert v.erklaerung(Verbindung.LOKAL) == v.ERKLAERUNG["lokal"]


# --- Start: lego und Umgebungen ---


@pytest.fixture
def caddy_attrappe(monkeypatch):
    monkeypatch.setattr(p, "caddy_kommando", lambda datei: [sys.executable, "-c", "pass", str(datei)])
    monkeypatch.setattr(p, "meldi_host", lambda: "192.168.8.10")


def _auftrag(tmp_path: Path) -> Startauftrag:
    return Startauftrag(KENNUNG, "Brand", tmp_path / "nas")


def test_lokal_ruft_lego_nie_auf(tmp_path, monkeypatch, caddy_attrappe):
    _zertifikat_json(tmp_path)
    marke = tmp_path / "lego_aufgerufen"
    skript = tmp_path / "lego.py"
    skript.write_text(f"import pathlib, sys\npathlib.Path({str(marke)!r}).write_text('x')\nsys.exit(1)\n")
    monkeypatch.setattr(z.socket, "gethostbyname_ex", lambda _: pytest.fail("DNS-Prüfung bei lokal"))
    d = p.dienste_fuer(tmp_path, _auftrag(tmp_path), lego=[sys.executable, str(skript)], verbindung=Verbindung.LOKAL)
    assert not marke.exists() and not (tmp_path / "logs" / "lego.log").exists()
    assert d.verbindung is Verbindung.LOKAL and d.zertifikat is None
    assert d.host == "192.168.8.10" and d.caddy.befehl.kommando[-1] == str(p.CADDYFILE)
    assert "MELDI_TLS_CERT" not in d.caddy.befehl.umgebung


def test_gespeicherte_wahl_lokal_gilt_auch_ohne_angabe(tmp_path, caddy_attrappe):
    _zertifikat_json(tmp_path)
    v.speichere_wahl(tmp_path, Verbindung.LOKAL)
    d = p.dienste_fuer(tmp_path, _auftrag(tmp_path), lego=[sys.executable, "-c", "raise SystemExit(1)"])
    assert d.verbindung is Verbindung.LOKAL and d.zertifikat is None


def test_gespeichert_desec_ohne_zertifikat_json_startet_lokal_ohne_lego(tmp_path, caddy_attrappe):
    v.speichere_wahl(tmp_path, Verbindung.DESEC)
    d = p.dienste_fuer(tmp_path, _auftrag(tmp_path), lego=[sys.executable, "-c", "raise SystemExit(1)"])
    assert d.verbindung is Verbindung.LOKAL and d.zertifikat is None


def test_lokal_setzt_ca_root_beim_server_und_caddy_dir_bei_caddy(tmp_path, monkeypatch, caddy_attrappe):
    monkeypatch.setenv("MELDI_CA_ROOT", "/aussen/root.crt")
    d = p.dienste_fuer(tmp_path, _auftrag(tmp_path), verbindung=Verbindung.LOKAL)
    erwartet = tmp_path / "caddy" / "pki" / "authorities" / "local" / "root.crt"
    assert d.ca_root == erwartet
    assert d.server.befehl.umgebung["MELDI_CA_ROOT"] == str(erwartet)
    assert d.caddy.befehl.umgebung["MELDI_CADDY_DIR"] == (tmp_path / "caddy").as_posix()


def test_server_umgebung_ca_root(tmp_path):
    auftrag = _auftrag(tmp_path)
    root = tmp_path / "root.crt"
    assert p.server_umgebung(tmp_path, auftrag, {}, ca_root=root)["MELDI_CA_ROOT"] == str(root)
    # Mit aktivem deSEC-Zertifikat nicht, auch nicht aus der Umgebung durchgereicht.
    assert "MELDI_CA_ROOT" not in p.server_umgebung(tmp_path, auftrag, {})
    assert "MELDI_CA_ROOT" not in p.server_umgebung(tmp_path, auftrag, {"MELDI_CA_ROOT": "/aussen/root.crt"})


def test_caddy_umgebung_hat_den_caddy_ordner_und_kein_geheimnis(tmp_path):
    basis = {"DESEC_TOKEN": "t", "MELDI_STARTER_TOKEN": "s", "MELDI_TLS_CERT": "alt", "MELDI_TLS_KEY": "alt", "X": "y"}
    u = p.caddy_umgebung("192.168.8.10", tmp_path, None, basis)
    assert u == {"X": "y", "MELDI_HOST": "192.168.8.10", "MELDI_CADDY_DIR": (tmp_path / "caddy").as_posix()}
    assert "\\" not in u["MELDI_CADDY_DIR"]


def test_rueckfall_von_desec_auf_die_lokale_ca(tmp_path, monkeypatch, caddy_attrappe):
    """Kein brauchbares Zertifikat und lego scheitert: lokale CA, also auch Root für den Server."""
    _zertifikat_json(tmp_path)
    monkeypatch.setattr(z.socket, "gethostbyname_ex", lambda _: (_ for _ in ()).throw(OSError("kein DNS")))
    d = p.dienste_fuer(
        tmp_path, _auftrag(tmp_path), lego=[sys.executable, "-c", "raise SystemExit(1)"], verbindung=Verbindung.DESEC
    )
    assert d.verbindung is Verbindung.DESEC and d.zertifikat is not None and not d.zertifikat.aktiv
    assert d.caddy.befehl.kommando[-1] == str(p.CADDYFILE)
    assert d.ca_root == v.ca_root(tmp_path) and "MELDI_CA_ROOT" in d.server.befehl.umgebung


# --- Übernahme der alten CA ---


def test_alte_ca_wird_uebernommen(tmp_path):
    quelle = _alte_ca(tmp_path / "alt")
    data = tmp_path / "data"
    assert v.uebernimm_alte_ca(data, [tmp_path / "alt"]) == tmp_path / "alt"
    ziel = data / "caddy" / "pki" / "authorities" / "local"
    assert sorted(d.name for d in ziel.iterdir()) == sorted(v.CA_DATEIEN)
    for name in v.CA_DATEIEN:
        assert (ziel / name).read_bytes() == (quelle / name).read_bytes()
    assert v.ca_root(data) == ziel / "root.crt"


@pytest.mark.skipif(sys.platform == "win32", reason="Dateimodi gibt es unter Windows nicht")
def test_schluessel_der_alten_ca_sind_nur_fuer_den_besitzer(tmp_path):
    _alte_ca(tmp_path / "alt")
    old = os.umask(0o000)  # auch mit offener umask
    try:
        v.uebernimm_alte_ca(tmp_path / "data", [tmp_path / "alt"])
    finally:
        os.umask(old)
    ziel = tmp_path / "data" / "caddy" / "pki" / "authorities" / "local"
    for name in v.CA_SCHLUESSEL:
        assert (ziel / name).stat().st_mode & 0o777 == 0o600


def test_vorhandenes_ziel_wird_nicht_ueberschrieben(tmp_path):
    _alte_ca(tmp_path / "alt")
    data = tmp_path / "data"
    ziel = data / "caddy" / "pki" / "authorities" / "local"
    ziel.mkdir(parents=True)
    (ziel / "root.crt").write_bytes(b"neu")
    assert v.uebernimm_alte_ca(data, [tmp_path / "alt"]) is None
    assert (ziel / "root.crt").read_bytes() == b"neu" and not (ziel / "root.key").exists()


def test_ohne_alten_ort_nichts_zu_uebernehmen(tmp_path):
    assert v.uebernimm_alte_ca(tmp_path / "data", [tmp_path / "gibtsnicht"]) is None
    assert not v.caddy_dir(tmp_path / "data").exists()


def test_root_ohne_schluessel_wird_nicht_uebernommen(tmp_path):
    _alte_ca(tmp_path / "alt", dateien=("root.crt", "intermediate.crt", "intermediate.key"))
    assert v.uebernimm_alte_ca(tmp_path / "data", [tmp_path / "alt"]) is None
    assert not v.ca_root(tmp_path / "data").exists()


def test_erster_brauchbarer_ort_gewinnt(tmp_path):
    _alte_ca(tmp_path / "a", dateien=("root.crt",))  # unbrauchbar
    zweiter = _alte_ca(tmp_path / "b")
    _alte_ca(tmp_path / "c")
    assert v.uebernimm_alte_ca(tmp_path / "data", [tmp_path / "a", tmp_path / "b", tmp_path / "c"]) == tmp_path / "b"
    ziel = tmp_path / "data" / "caddy" / "pki" / "authorities" / "local"
    assert (ziel / "root.key").read_bytes() == (zweiter / "root.key").read_bytes()


def test_zwischenzertifikat_ist_nicht_noetig(tmp_path):
    _alte_ca(tmp_path / "alt", dateien=("root.crt", "root.key"))
    assert v.uebernimm_alte_ca(tmp_path / "data", [tmp_path / "alt"]) == tmp_path / "alt"


def test_uebernahme_scheitert_ohne_halbe_ca_und_ohne_inhalte_im_log(tmp_path, monkeypatch, caplog):
    _alte_ca(tmp_path / "alt")
    original = Path.write_bytes
    schreibt = 0

    def kaputt(self, daten):
        nonlocal schreibt
        schreibt += 1
        if schreibt == 2:
            raise PermissionError(13, "Zugriff verweigert")
        return original(self, daten)

    monkeypatch.setattr(Path, "write_bytes", kaputt)
    monkeypatch.setattr(v, "WINDOWS", True)  # alle Dateien über write_bytes
    with caplog.at_level("INFO", logger="meldi.starter"):
        assert v.uebernimm_alte_ca(tmp_path / "data", [tmp_path / "alt"]) is None
    ziel = tmp_path / "data" / "caddy" / "pki" / "authorities" / "local"
    assert list(ziel.iterdir()) == []  # nichts Halbes, das beim nächsten Start als übernommen gälte
    assert str(tmp_path / "alt") in caplog.text and "inhalt von" not in caplog.text


def test_uebernahme_geschieht_nur_einmal_auch_nach_loeschen_von_data_caddy(tmp_path):
    """Wer `data\\caddy\\` löscht, will eine neue CA und nicht die alte aus dem Profil zurück."""
    _alte_ca(tmp_path / "alt")
    data = tmp_path / "data"
    assert v.uebernimm_alte_ca(data, [tmp_path / "alt"]) == tmp_path / "alt"
    shutil.rmtree(v.caddy_dir(data))
    assert v.uebernimm_alte_ca(data, [tmp_path / "alt"]) is None
    assert not v.caddy_dir(data).exists()


def test_erster_aufruf_ohne_alte_ca_setzt_die_marke_ebenfalls(tmp_path):
    data = tmp_path / "data"
    assert v.uebernimm_alte_ca(data, [tmp_path / "gibtsnicht"]) is None
    assert json.loads((data / "einstellungen.json").read_text(encoding="utf-8")) == {"ca_uebernahme_geprueft": True}
    _alte_ca(tmp_path / "alt")  # taucht erst später auf: wird nicht mehr übernommen
    assert v.uebernimm_alte_ca(data, [tmp_path / "alt"]) is None
    assert not v.ca_root(data).exists()


def test_marke_und_verbindungswahl_ueberschreiben_sich_nicht(tmp_path):
    v.speichere_wahl(tmp_path, Verbindung.LOKAL)
    v.uebernimm_alte_ca(tmp_path, [tmp_path / "gibtsnicht"])
    assert v.lade_wahl(tmp_path) is Verbindung.LOKAL
    v.speichere_wahl(tmp_path, Verbindung.DESEC)
    assert json.loads((tmp_path / "einstellungen.json").read_text(encoding="utf-8")) == {
        "verbindung": "desec", "ca_uebernahme_geprueft": True,
    }
    _alte_ca(tmp_path / "alt")
    assert v.uebernimm_alte_ca(tmp_path, [tmp_path / "alt"]) is None
    assert [d.name for d in tmp_path.iterdir() if d.name.endswith(".tmp")] == []


@pytest.mark.parametrize("inhalt", [b"", b"kein json", b"[]", b"\xff\xfe\x00"])
def test_marke_setzen_ueberlebt_kaputte_einstellungen(tmp_path, inhalt):
    (tmp_path / "einstellungen.json").write_bytes(inhalt)
    assert v.uebernimm_alte_ca(tmp_path, [tmp_path / "gibtsnicht"]) is None
    assert json.loads((tmp_path / "einstellungen.json").read_text(encoding="utf-8")) == {"ca_uebernahme_geprueft": True}


def test_uebernahme_im_start_laeuft_vor_caddy_und_stoppt_den_start_nicht(tmp_path, monkeypatch, caddy_attrappe):
    _alte_ca(tmp_path / "alt")
    monkeypatch.setattr(v, "standard_orte", lambda: [tmp_path / "alt"])
    p.dienste_fuer(tmp_path / "data", _auftrag(tmp_path), verbindung=Verbindung.LOKAL)
    assert v.ca_root(tmp_path / "data").is_file()


def test_standard_orte_enthalten_das_profil(monkeypatch, tmp_path, echte_standard_orte):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    assert echte_standard_orte()[-2:] == [
        tmp_path / "xdg" / "caddy", tmp_path / "home" / ".local" / "share" / "caddy"
    ]


# --- Fingerabdruck ---


def test_fingerabdruck_ist_sha256_ueber_die_der_form(tmp_path):
    from cryptography import x509
    from cryptography.hazmat.primitives import serialization

    pem = _root_pem()
    datei = tmp_path / "root.crt"
    datei.write_bytes(pem)
    der = x509.load_pem_x509_certificate(pem).public_bytes(serialization.Encoding.DER)
    erwartet = ":".join(f"{b:02X}" for b in hashlib.sha256(der).digest())
    assert v.fingerabdruck(datei) == erwartet
    assert len(erwartet.split(":")) == 32 and erwartet == erwartet.upper()


def test_fingerabdruck_fehlende_und_kaputte_datei(tmp_path):
    assert v.fingerabdruck(tmp_path / "gibtsnicht.crt") is None
    kaputt = tmp_path / "root.crt"
    kaputt.write_bytes(b"-----BEGIN CERTIFICATE-----\nkaputt\n-----END CERTIFICATE-----\n")
    assert v.fingerabdruck(kaputt) is None
    kaputt.write_bytes(b"")
    assert v.fingerabdruck(kaputt) is None


def test_fingerabdruck_kurz():
    voll = ":".join(f"{b:02X}" for b in range(32))
    assert v.fingerabdruck_kurz(voll) == "00:01:02:03:…:1C:1D:1E:1F"
    assert v.fingerabdruck_kurz("AB:CD") == "AB:CD"


# --- Anzeige ---


def test_oeffnen_ziel_ist_immer_localhost():
    assert p.oeffnen_ziel(None) == "http://localhost:8000/"
    assert p.oeffnen_ziel("https://192.168.8.10/elw/#z=e") == "http://localhost:8000/elw/#z=e"
    assert p.oeffnen_ziel(f"https://{NAME}/elw/#z=e") == "http://localhost:8000/elw/#z=e"
    assert p.oeffnen_ziel("https://192.168.8.10/elw/") == "http://localhost:8000/elw/"


@pytest.mark.parametrize("host", ["localhost", "127.0.0.1", "127.0.1.1"])
def test_warnung_bei_unbrauchbarem_host(host):
    assert v.host_warnung(host) == "Handys erreichen diese Adresse nicht. MELDI_HOST setzen."


@pytest.mark.parametrize("host", ["192.168.8.10", NAME, "10.0.0.5", "elw.local"])
def test_keine_warnung_bei_brauchbarem_host(host):
    assert v.host_warnung(host) is None


def test_adresse_ohne_caddy_ist_nicht_erreichbar():
    assert v.adresse_text(True, "https://192.168.8.10/") == "https://192.168.8.10/"
    assert v.adresse_text(False, "http://localhost:8000/") == "nicht erreichbar, Caddy läuft nicht"


def test_caddy_zeile_nennt_die_verbindungsart():
    assert v.caddy_zeile(Verbindung.LOKAL, False, None, None) == v.CaddyZeile("läuft, Lokal")
    assert v.caddy_zeile(Verbindung.DESEC, True, None, None) == v.CaddyZeile("läuft, deSEC")
    assert v.caddy_zeile(Verbindung.DESEC, False, None, None) == v.CaddyZeile("läuft, lokale CA statt deSEC", gelb=True)
    assert v.caddy_zeile(Verbindung.LOKAL, False, "Caddy nicht gefunden", None).text == (
        "Caddy nicht gefunden: Handys erreichen den Server nicht"
    )
    assert v.caddy_zeile(Verbindung.LOKAL, False, None, "abgestürzt (Code 1), Log: c.log").text.startswith("abgestürzt")


def test_qr_ansicht_melder_und_zertifikat(tmp_path):
    root = tmp_path / "root.crt"
    melder = v.qr_ansicht(False, "https://192.168.8.10/melder/#z=m", "192.168.8.10", root)
    assert melder.link == "https://192.168.8.10/melder/#z=m" and melder.text == v.QR_MELDER_TEXT
    assert v.qr_ansicht(False, None, "192.168.8.10", None).link is None

    wartet = v.qr_ansicht(True, "https://192.168.8.10/melder/#z=m", "192.168.8.10", root)  # Caddy startet noch
    assert wartet.link is None and wartet.platzhalter == "Zertifikat wird erzeugt…"

    root.write_bytes(_root_pem())
    zertifikat = v.qr_ansicht(True, "https://192.168.8.10/melder/#z=m", "192.168.8.10", root)
    assert zertifikat.link == "http://192.168.8.10/zertifikat"
    kurz = v.fingerabdruck_kurz(v.fingerabdruck(root))
    assert kurz in zertifikat.text and "Einmal je Handy" in zertifikat.text
    assert "#z=" not in zertifikat.link  # nie ein Zugangscode im Zertifikat-QR


# --- Caddyfiles (nur mit caddy im PATH, die CI hat es nicht) ---


@pytest.fixture(scope="module")
def adaptiert(tmp_path_factory):
    if CADDY is None:
        pytest.skip("caddy nicht installiert")
    ordner = tmp_path_factory.mktemp("caddy mit leerzeichen")
    umgebung = {
        **os.environ, "MELDI_HOST": "192.168.8.10", "MELDI_CADDY_DIR": (ordner / "caddy").as_posix(),
        "MELDI_TLS_CERT": (ordner / "meldi.crt").as_posix(), "MELDI_TLS_KEY": (ordner / "meldi.key").as_posix(),
    }

    def adaptiere(datei: str) -> dict:
        ergebnis = subprocess.run(
            [CADDY, "adapt", "--adapter", "caddyfile", "--config", str(PROJECT_DIR / "deploy" / datei)],
            env=umgebung, capture_output=True, text=True, check=True,
        )
        return json.loads(ergebnis.stdout)

    return adaptiere, ordner


@pytest.mark.parametrize("datei", ["Caddyfile", "Caddyfile.zertifikat"])
def test_caddyfile_legt_ca_im_datenordner_ab_und_installiert_nichts(adaptiert, datei):
    adaptiere, ordner = adaptiert
    config = adaptiere(datei)
    assert config["storage"] == {"module": "file_system", "root": (ordner / "caddy").as_posix()}
    assert config["apps"]["pki"]["certificate_authorities"]["local"]["install_trust"] is False
    assert config["admin"]["config"]["persist"] is False  # kein `autosave.json` im Benutzerprofil


@pytest.mark.parametrize("datei", ["Caddyfile", "Caddyfile.zertifikat"])
def test_caddyfile_hat_keinen_localhost_block(adaptiert, datei):
    adaptiere, _ = adaptiert
    text = json.dumps(adaptiere(datei))
    assert "localhost" not in text
    zeilen = (PROJECT_DIR / "deploy" / datei).read_text(encoding="utf-8").splitlines()
    assert not [z for z in zeilen if z.startswith(("https://localhost", "http://localhost"))]


def test_caddyfile_zertifikat_hoert_nur_auf_https(adaptiert):
    adaptiere, _ = adaptiert
    server = adaptiere("Caddyfile.zertifikat")["apps"]["http"]["servers"]
    assert [s["listen"] for s in server.values()] == [[":443"]]


def test_caddyfile_lokal_gibt_per_http_nur_zertifikat_frei(adaptiert):
    adaptiere, _ = adaptiert
    server = adaptiere("Caddyfile")["apps"]["http"]["servers"]
    http = next(s for s in server.values() if s["listen"] == [":80"])
    https = next(s for s in server.values() if s["listen"] == [":443"])
    assert len(server) == 2 and len(http["routes"]) == 1
    (route,) = http["routes"]
    assert route["match"] == [{"host": ["192.168.8.10"]}]
    gruppen = route["handle"][0]["routes"]
    weiterleitungen = [
        (r["match"][0]["path"], [h["handler"] for h in r["handle"][0]["routes"][0]["handle"]])
        for r in gruppen if r.get("match")
    ]
    assert weiterleitungen == [(["/zertifikat*"], ["reverse_proxy"])]
    umleitung = next(r for r in gruppen if not r.get("match"))
    kopf = umleitung["handle"][0]["routes"][0]["handle"][0]
    assert kopf["handler"] == "static_response" and kopf["status_code"] == 308
    assert kopf["headers"]["Location"] == ["https://{http.request.host}{http.request.uri}"]
    assert "reverse_proxy" not in json.dumps(umleitung)
    assert "reverse_proxy" in json.dumps(https)  # die eigentliche App gibt es nur per HTTPS
