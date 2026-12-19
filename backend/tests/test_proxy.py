"""Meldi hinter einem eigenen Reverse Proxy: Einstellungen aus `einstellungen.json` (Startfenster ohne Tk)."""

import json
import sys
from pathlib import Path

import pytest

from app.starter import proxy as px
from app.starter import prozesse as p
from app.starter.ordner import Startauftrag
from app.starter.proxy import EigenerProxy, ProxyFehler

KENNUNG = "a" * 32
ADRESSE = "https://meldi.beispiel.org"


def _einstellungen(data_dir: Path, **werte) -> None:
    (data_dir / "einstellungen.json").write_text(json.dumps(werte), encoding="utf-8")


def _auftrag(tmp_path: Path) -> Startauftrag:
    return Startauftrag(KENNUNG, "Brand", tmp_path / "nas")


@pytest.fixture
def mit_vorbau(monkeypatch):
    monkeypatch.setattr(p, "caddy_kommando", lambda datei: [sys.executable, "-c", "pass", str(datei)])
    monkeypatch.setattr(p, "meldi_host", lambda: "192.168.8.10")


@pytest.fixture
def ohne_vorbau(monkeypatch):
    monkeypatch.setattr(p, "caddy_kommando", lambda datei: None)
    monkeypatch.setattr(p, "meldi_host", lambda: "192.168.8.10")


# --- Server-Kommando ---


def test_server_kommando_nennt_forwarded_allow_ips_ausdruecklich():
    kommando = p.server_kommando()
    assert kommando[kommando.index("--forwarded-allow-ips") + 1] == "127.0.0.1"
    assert kommando[kommando.index("--host") + 1] == "127.0.0.1" and kommando[kommando.index("--port") + 1] == "8000"


def test_einstellungen_gehen_ins_server_kommando():
    proxy = EigenerProxy(lauschadresse="192.168.8.10", port=9000, proxy_adressen=("192.168.8.2", "10.0.0.0/24"))
    kommando = p.server_kommando(proxy)
    assert kommando[kommando.index("--host") + 1] == "192.168.8.10"
    assert kommando[kommando.index("--port") + 1] == "9000"
    assert kommando[kommando.index("--forwarded-allow-ips") + 1] == "192.168.8.2,10.0.0.0/24"


# --- Lesen ---


def test_ohne_datei_gelten_die_vorgaben(tmp_path):
    assert px.lade(tmp_path) == EigenerProxy("", "127.0.0.1", 8000, ("127.0.0.1",))


@pytest.mark.parametrize("inhalt", [b"{kaputt", b"\xff\xfe\x00", b"[1, 2]", b""])
def test_kaputte_datei_gibt_die_vorgaben(tmp_path, inhalt):
    (tmp_path / "einstellungen.json").write_bytes(inhalt)
    assert px.lade(tmp_path) == EigenerProxy()


def test_werte_werden_gelesen(tmp_path):
    _einstellungen(
        tmp_path, adresse=f" {ADRESSE}/ ", lauschadresse="192.168.8.10", port=9000, proxy_adressen=["192.168.8.2"],
        verbindung="lokal",
    )
    assert px.lade(tmp_path) == EigenerProxy(ADRESSE, "192.168.8.10", 9000, ("192.168.8.2",))


def test_datei_mit_bom_wird_gelesen(tmp_path):
    (tmp_path / "einstellungen.json").write_bytes(b"\xef\xbb\xbf" + json.dumps({"adresse": ADRESSE}).encode())
    assert px.lade(tmp_path).adresse == ADRESSE


def test_stern_wird_abgelehnt(tmp_path):
    for eintrag in ("*", " * "):
        _einstellungen(tmp_path, proxy_adressen=["127.0.0.1", eintrag])
        with pytest.raises(ProxyFehler, match=r"proxy_adressen: »\*« ist nicht erlaubt"):
            px.lade(tmp_path)


@pytest.mark.parametrize("eintrag", ["0.0.0.0/0", "::/0", "10.0.0.0/7", "10.0.0.0/1", "2001:db8::/31"])
def test_zu_weite_netze_werden_abgelehnt(tmp_path, eintrag):
    _einstellungen(tmp_path, proxy_adressen=["127.0.0.1", eintrag])
    with pytest.raises(ProxyFehler, match=r"proxy_adressen: .* ist zu weit und nicht erlaubt"):
        px.lade(tmp_path)


@pytest.mark.parametrize(("eintrag", "erwartet"), [
    ("10.0.0.0/8", "10.0.0.0/8"), ("2001:db8::/32", "2001:db8::/32"), ("192.168.8.2", "192.168.8.2"),
    ("192.168.8.2/32", "192.168.8.2/32"), ("::1", "::1"), (" 192.168.8.0/24 ", "192.168.8.0/24"),
    ("192.168.8.2/24", "192.168.8.0/24"),  # Host-Bits: uvicorn prüft streng, also normalisiert weitergeben
])
def test_proxy_adressen_gehen_normalisiert_weiter(tmp_path, eintrag, erwartet):
    _einstellungen(tmp_path, proxy_adressen=[eintrag])
    assert px.lade(tmp_path).proxy_adressen == (erwartet,)


@pytest.mark.parametrize(
    ("schluessel", "wert"),
    [
        ("proxy_adressen", []), ("proxy_adressen", "127.0.0.1"), ("proxy_adressen", ["proxy.example"]),
        ("proxy_adressen", [5]), ("port", 0), ("port", 70000), ("port", "8000"), ("port", True),
        ("lauschadresse", "meldi"), ("lauschadresse", 5), ("adresse", "meldi.beispiel.org"),
        ("adresse", "ftp://meldi.beispiel.org"), ("adresse", "https://meldi.beispiel.org/pfad"), ("adresse", 5),
        ("adresse", "https://meldi.beispiel.org:abc"), ("adresse", "https://meldi.beispiel.org:99999"),
        ("adresse", "https://nutzer:kennwort@meldi.beispiel.org"), ("adresse", "https://nutzer@meldi.beispiel.org"),
        ("adresse", "https://meldi.beispiel.org?x=1"),
    ],
)
def test_unbrauchbare_werte_werden_mit_dem_schluessel_gemeldet(tmp_path, schluessel, wert):
    _einstellungen(tmp_path, **{schluessel: wert})
    with pytest.raises(ProxyFehler, match=f"^einstellungen.json im Datenordner: {schluessel}: "):
        px.lade(tmp_path)


def test_localhost_als_lauschadresse_heisst_loopback(tmp_path):
    _einstellungen(tmp_path, lauschadresse="localhost")
    assert px.lade(tmp_path).lauschadresse == "127.0.0.1"


# --- Hinweise ---


def test_loopback_ohne_weiteres_ist_ruhig():
    proxy = EigenerProxy(adresse=ADRESSE)
    assert proxy.hinweise == [] and proxy.zeile == ("Eigener Proxy, Meldi lauscht auf 127.0.0.1:8000", False)


@pytest.mark.parametrize("lausch", ["192.168.8.10", "0.0.0.0", "::"])
def test_nicht_loopback_gibt_dauerhaft_einen_gelben_hinweis(lausch):
    proxy = EigenerProxy(adresse=ADRESSE, lauschadresse=lausch, port=9000)
    assert not proxy.loopback and proxy.zeile[1] is True
    (hinweis,) = proxy.hinweise
    assert "unverschlüsselt" in hinweis and "vertrauenswürdigen Netz" in hinweis and "Port 9000" in hinweis
    assert "Firewall" in hinweis and f"{lausch}:9000" in hinweis


def test_ohne_adresse_im_lan_warnt_auch_vor_dem_browser_ohne_sitzung():
    proxy = EigenerProxy(lauschadresse="192.168.8.10", port=9000)
    assert len(proxy.hinweise) == 3 and "http://192.168.8.10:9000/" in proxy.hinweise[2]
    assert "keine Sitzung" in proxy.hinweise[2]
    assert len(EigenerProxy(adresse=ADRESSE, lauschadresse="192.168.8.10").hinweise) == 1  # geöffnet wird über die Adresse


def test_http_adresse_gibt_einen_gelben_hinweis(tmp_path):
    _einstellungen(tmp_path, adresse="http://meldi.beispiel.org:8080/")
    proxy = px.lade(tmp_path)
    assert proxy.adresse == "http://meldi.beispiel.org:8080"  # erlaubt, aber nicht ruhig
    assert proxy.hinweise == [px.ADRESSE_HTTP] and proxy.zeile[1] is True
    assert "keine Sitzung" in px.ADRESSE_HTTP and "https://" in px.ADRESSE_HTTP


def test_adresse_mit_gueltigem_port_wird_angenommen(tmp_path):
    _einstellungen(tmp_path, adresse="https://meldi.beispiel.org:8443/")
    assert px.lade(tmp_path).adresse == "https://meldi.beispiel.org:8443"


def test_ohne_adresse_gibt_es_einen_hinweis_und_keine_qr_codes():
    proxy = EigenerProxy()
    assert proxy.hinweise == [px.ADRESSE_FEHLT] and proxy.zeile[1] is True
    assert "QR-Codes" in px.ADRESSE_FEHLT and "QR" in px.QR_FEHLT


@pytest.mark.parametrize(
    ("lausch", "adresse", "server", "browser"),
    [
        ("127.0.0.1", "", "http://127.0.0.1:9000", "http://localhost:9000/"),
        ("127.0.0.1", ADRESSE, "http://127.0.0.1:9000", "http://localhost:9000/"),  # Loopback: localhost ist sicher
        ("0.0.0.0", ADRESSE, "http://127.0.0.1:9000", "http://localhost:9000/"),
        ("192.168.8.10", "", "http://192.168.8.10:9000", "http://192.168.8.10:9000/"),
        # Über die LAN-Adresse per HTTP bekäme der Browser keine Sitzung (Cookie nur über HTTPS): lieber über die Adresse.
        ("192.168.8.10", ADRESSE, "http://192.168.8.10:9000", ADRESSE + "/"),
        ("::", "", "http://[::1]:9000", "http://[::1]:9000/"),
    ],
)
def test_startfenster_erreicht_den_server_unter_seiner_lauschadresse(lausch, adresse, server, browser):
    proxy = EigenerProxy(adresse=adresse, lauschadresse=lausch, port=9000)
    assert p.server_url(proxy) == proxy.server_url == server  # die Abfrage geht immer an die Lauschadresse
    assert p.lokale_adresse(proxy) == browser
    assert p.oeffnen_ziel("https://x/elw/#z=e", browser) == browser + "elw/#z=e"


def test_ohne_eigenen_proxy_bleibt_die_lokale_adresse():
    assert p.server_url() == "http://127.0.0.1:8000" and p.lokale_adresse() == "http://localhost:8000/"


# --- Zusammenspiel in dienste_fuer ---


def test_mit_vorbau_werden_die_einstellungen_ignoriert(tmp_path, mit_vorbau):
    # Auch ein `*`, das ohne Vorbau abgelehnt würde: Hier gilt nichts davon.
    _einstellungen(tmp_path, adresse=ADRESSE, lauschadresse="0.0.0.0", port=9000, proxy_adressen=["*"])
    d = p.dienste_fuer(tmp_path, _auftrag(tmp_path))
    assert d.proxy is None and d.caddy is not None
    assert d.server.befehl.kommando == p.server_kommando()
    assert d.server.befehl.kommando[-6:] == ["--host", "127.0.0.1", "--port", "8000", "--forwarded-allow-ips", "127.0.0.1"]
    assert d.server.befehl.umgebung["MELDI_ADRESSE"] == "https://192.168.8.10"  # nicht die Adresse aus der Datei
    assert d.adresse == "http://localhost:8000/"  # Caddy läuft noch nicht


def test_ohne_vorbau_gelten_die_einstellungen(tmp_path, ohne_vorbau):
    _einstellungen(tmp_path, adresse=ADRESSE, lauschadresse="192.168.8.10", port=9000, proxy_adressen=["192.168.8.2"])
    d = p.dienste_fuer(tmp_path, _auftrag(tmp_path))
    assert d.caddy is None and d.caddy_fehler is None  # gewollt, kein Fehler
    assert d.proxy == EigenerProxy(ADRESSE, "192.168.8.10", 9000, ("192.168.8.2",))
    assert d.server.befehl.kommando[-6:] == [
        "--host", "192.168.8.10", "--port", "9000", "--forwarded-allow-ips", "192.168.8.2",
    ]
    assert d.server.befehl.umgebung["MELDI_ADRESSE"] == ADRESSE
    assert "MELDI_ADRESSE_FEHLT" not in d.server.befehl.umgebung
    assert d.adresse == ADRESSE + "/" and d.host == "meldi.beispiel.org"


def test_ohne_vorbau_und_ohne_adresse_bleibt_der_hinweis(tmp_path, ohne_vorbau):
    d = p.dienste_fuer(tmp_path, _auftrag(tmp_path))
    assert d.proxy.hinweise == [px.ADRESSE_FEHLT]
    # Keine Adresse für die Handys: Der Server bekommt das Kennzeichen und liefert keine QR-Codes aus.
    assert d.server.befehl.umgebung["MELDI_ADRESSE"] == "" and d.server.befehl.umgebung["MELDI_ADRESSE_FEHLT"] == "true"
    assert d.adresse == "http://localhost:8000/"


def test_eigener_proxy_ist_mit_vorbau_none_und_prueft_ohne_vorbau_frueh(tmp_path, mit_vorbau, monkeypatch):
    _einstellungen(tmp_path, port=0)
    assert p.eigener_proxy(tmp_path) is None  # mit Vorbau zählt nichts davon
    monkeypatch.setattr(p, "caddy_kommando", lambda datei: None)
    with pytest.raises(ProxyFehler, match="^einstellungen.json im Datenordner: port: "):
        p.eigener_proxy(tmp_path)


def test_ohne_vorbau_lehnt_stern_beim_start_ab(tmp_path, ohne_vorbau):
    _einstellungen(tmp_path, proxy_adressen=["*"])
    with pytest.raises(ProxyFehler, match="nicht erlaubt"):
        p.dienste_fuer(tmp_path, _auftrag(tmp_path))


def test_ohne_vorbau_gibt_es_weder_lego_noch_lokale_ca(tmp_path, ohne_vorbau):
    (tmp_path / "zertifikat.json").write_text(json.dumps({"namen": ["x"], "desec_token": "t"}), encoding="utf-8")
    d = p.dienste_fuer(tmp_path, _auftrag(tmp_path), lego=[sys.executable, "-c", "raise SystemExit('lego gestartet')"])
    assert d.zertifikat is None and d.ca_root is None and "MELDI_CA_ROOT" not in d.server.befehl.umgebung
    assert not (tmp_path / "logs" / "lego.log").exists() and not (tmp_path / "caddy").exists()


def test_ohne_vorbau_laeuft_der_server_ohne_caddy_hinweis(tmp_path, ohne_vorbau):
    d = p.dienste_fuer(tmp_path, _auftrag(tmp_path))
    d.server.befehl = p.Befehl("server", [sys.executable, "-c", "import time; time.sleep(30)"], {}, tmp_path)
    d.starten()
    try:
        assert d.server.laeuft and not d.abgestuerzt and d.caddy_fehler is None
    finally:
        d.stoppen(5)
