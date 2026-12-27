"""`meldi server` als echter Prozess: Aufsicht, Neustart je Wechsel, Hochfahren, Fehler beim Start.

Jeder Test hat einen eigenen Datenordner und Port. Gewartet wird nur auf Bedingungen mit Frist.
"""

import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx
import pytest

from app import passwort as elw_passwort
from app.config import BACKEND_DIR
from app.starter.prozesse import StarterSperre

PASSWORT = "Löschzug-Geheim 2026"
WARTET = "Meldi wartet auf den Einsatzordner. Bitte kurz warten oder im ELW prüfen."
FRIST = 60


def warte(bedingung: Callable[[], object], was: str, frist: float = FRIST):
    ende = time.monotonic() + frist
    while not (ergebnis := bedingung()):
        assert time.monotonic() < ende, f"Nicht eingetreten: {was}"
        time.sleep(0.05)
    return ergebnis


def _freier_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Meldi:
    """`python -m app.cli server` mit eigenem Datenordner."""

    def __init__(self, tmp_path: Path, *, hauptordner: bool = True) -> None:
        self.data_dir, self.nas = tmp_path / "daten", tmp_path / "nas"
        self.data_dir.mkdir()
        self.nas.mkdir()
        self.port = _freier_port()
        self.url = f"http://127.0.0.1:{self.port}"
        self.einstellungen = {"port": self.port, "adresse": self.url}
        if hauptordner:
            self.einstellungen["hauptordner"] = str(self.nas)
        self.schreibe_einstellungen()
        elw_passwort.setze(self.data_dir, PASSWORT)
        self.ausgabe = tmp_path / "meldi-server.txt"
        self.prozess: subprocess.Popen | None = None
        self._clients: list[httpx.Client] = []

    def schreibe_einstellungen(self, **werte) -> None:
        self.einstellungen.update(werte)
        (self.data_dir / "einstellungen.json").write_text(json.dumps(self.einstellungen), encoding="utf-8")

    def umgebung(self) -> dict[str, str]:
        umgebung = {
            k: v
            for k, v in os.environ.items()
            if not k.startswith(("MELDI_EINSATZ_", "MELDI_VERWALTUNG", "MELDI_ABLAGE_", "MELDI_ADRESSE"))
        }
        return umgebung | {
            "MELDI_DATA_DIR": str(self.data_dir),
            "MELDI_STT_ENABLED": "false",
            "MELDI_COOKIE_SECURE": "false",
            "PYTHONIOENCODING": "utf-8",
        }

    def kommando(self) -> list[str]:
        return [sys.executable, "-m", "app.cli", "server"]

    def log(self) -> str:
        dateien = [self.ausgabe, *sorted((self.data_dir / "logs").glob("*.log"))]
        return "\n".join(p.read_text(encoding="utf-8", errors="replace") for p in dateien if p.is_file())

    def status(self) -> dict | None:
        try:
            r = httpx.get(f"{self.url}/api/verwaltung/status", timeout=2, trust_env=False)
        except httpx.HTTPError:
            return None
        return r.json() if r.status_code == 200 else None

    def start(self) -> None:
        with self.ausgabe.open("ab") as ausgabe:
            self.prozess = subprocess.Popen(
                self.kommando(),
                cwd=BACKEND_DIR,
                env=self.umgebung(),
                stdin=subprocess.DEVNULL,
                stdout=ausgabe,
                stderr=subprocess.STDOUT,
                start_new_session=os.name == "posix",  # so räumt `stop` auch ein übrig gebliebenes Kind weg
            )

        def bereit():
            assert self.prozess.poll() is None, f"meldi server endete mit {self.prozess.poll()}:\n{self.log()[-3000:]}"
            return self.status()

        warte(bereit, "meldi server antwortet")

    def stop(self) -> None:
        if self.prozess is None:
            return
        if self.prozess.poll() is None:
            self.prozess.terminate()
            try:
                self.prozess.wait(30)
            except subprocess.TimeoutExpired:
                self.prozess.kill()
                self.prozess.wait(10)
        if os.name == "posix":
            try:
                os.killpg(self.prozess.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        self.prozess = None
        # Unter Windows enden die Prozesse darunter erst kurz nach dem gestarteten (Job-Objekt).
        warte(self._ist_weg, "nach dem Stoppen sind Sperre des Datenordners und Port frei")

    def _ist_weg(self) -> bool:
        sperre = StarterSperre(self.data_dir)
        if not sperre.erwerben():
            return False
        sperre.freigeben()
        with socket.socket() as s:
            s.settimeout(1)
            return s.connect_ex(("127.0.0.1", self.port)) != 0

    def schliesse(self) -> None:
        self.stop()
        for client in self._clients:
            client.close()

    def client(self) -> httpx.Client:
        """Ein Browser: eigene Cookies, ohne offene Verbindungen über einen Neustart hinweg."""
        c = httpx.Client(
            base_url=self.url, timeout=20, trust_env=False, limits=httpx.Limits(max_keepalive_connections=0)
        )
        self._clients.append(c)
        return c

    def elw(self, name: str = "Erika ELW") -> httpx.Client:
        c = self.client()
        r = c.post("/api/verwaltung/anmelden", json={"name": name, "funktion": "ELW", "passwort": PASSWORT})
        assert r.status_code == 200, r.text
        return c

    def wechsle(self, c: httpx.Client, pfad: str, body: dict | None = None) -> str | None:
        """Wechsel auslösen und auf den neu gestarteten Server warten. Gibt die Kennung zurück."""
        r = c.post(f"/api/verwaltung/{pfad}", json=body)
        assert r.status_code == 202, r.text
        alt = r.json()["start_id"]
        warte(lambda: (s := self.status()) is not None and s["start_id"] != alt, f"Neustart nach {pfad}")
        return r.json()["kennung"]

    def anlegen(self, c: httpx.Client, bezeichnung: str) -> str:
        return self.wechsle(c, "einsaetze", {"bezeichnung": bezeichnung})

    def fortsetzen(self, c: httpx.Client, kennung: str, **body) -> None:
        self.wechsle(c, f"einsaetze/{kennung}/fortsetzen", body)

    def melder(self, elw: httpx.Client) -> tuple[httpx.Client, dict]:
        """Angemeldeter Melder mit dem Code aus dem QR-Link, dazu die Anmeldedaten."""
        r = elw.get("/api/zugang")
        assert r.status_code == 200, r.text
        link = next(z["link"] for z in r.json() if z["rolle"] == "melder")
        daten = {"name": "Max", "rolle": "melder", "funktion": "EA Brand", "zugang": link.split("#z=")[1]}
        c = self.client()
        r = c.post("/api/auth/login", json=daten)
        assert r.status_code == 200, r.text
        return c, daten

    def ordner_von(self, c: httpx.Client, kennung: str) -> Path:
        einsaetze = c.get("/api/verwaltung/einsaetze").json()["einsaetze"]
        return Path(next(e for e in einsaetze if e["kennung"] == kennung)["ordner"])


@pytest.fixture
def meldi(tmp_path):
    m = Meldi(tmp_path)
    yield m
    m.schliesse()


def _sende(c: httpx.Client, inhalt: str) -> None:
    r = c.post("/api/messages", json={"an": "ELW", "inhalt": inhalt})
    assert r.status_code == 201, r.text


def _inhalte(c: httpx.Client) -> list[str]:
    r = c.get("/api/messages")
    assert r.status_code == 200, r.text
    return sorted(n["inhalt"] for n in r.json())


def test_server_ohne_einsatz_legt_einen_an_und_startet_neu(meldi):
    meldi.start()
    assert meldi.status()["einsatz_laeuft"] is False
    elw = meldi.elw()
    assert elw.get("/api/verwaltung/einsaetze").json()["aktiv"] is None

    kennung = meldi.anlegen(elw, "Brand A")
    status = elw.get("/api/verwaltung/status").json()
    assert status["einsatz_laeuft"] is True and status["angemeldet"] is True
    me = elw.get("/api/auth/me")
    assert me.status_code == 200, me.text
    assert (me.json()["einsatz"], me.json()["rolle"]) == ("Brand A", "elw")
    assert elw.get("/api/verwaltung/einsaetze").json()["aktiv"] == kennung
    ordner = list(meldi.nas.iterdir())
    assert len(ordner) == 1 and (ordner[0] / "meldi-einsatz.json").is_file()


def test_wechsel_und_rueckkehr_trennen_die_nachrichten(meldi):
    meldi.start()
    elw = meldi.elw()
    a = meldi.anlegen(elw, "Brand A")
    _sende(elw, "Nur in A")
    melder, daten_a = meldi.melder(elw)
    platz = meldi.client()
    r = platz.post("/api/auth/login", json={"name": "Zwei", "rolle": "elw", "funktion": "ELW", "passwort": PASSWORT})
    assert r.status_code == 200, r.text

    meldi.anlegen(elw, "Brand B")
    assert _inhalte(elw) == []
    assert platz.get("/api/auth/me").json()["einsatz"] == "Brand B"
    assert melder.get("/api/auth/me").status_code == 401
    assert meldi.client().post("/api/auth/login", json=daten_a).status_code == 403
    _sende(elw, "Nur in B")

    meldi.fortsetzen(elw, a)
    assert elw.get("/api/auth/me").json()["einsatz"] == "Brand A"
    assert _inhalte(elw) == ["Nur in A"]


def test_nach_dem_neustart_laeuft_der_letzte_einsatz_weiter(meldi):
    meldi.start()
    elw = meldi.elw()
    meldi.anlegen(elw, "Brand A")
    melder, daten = meldi.melder(elw)

    meldi.stop()
    meldi.start()
    assert meldi.status()["einsatz_laeuft"] is True
    assert elw.get("/api/auth/me").json()["einsatz"] == "Brand A"
    assert melder.get("/api/auth/me").status_code == 200

    meldi.wechsle(elw, "beenden")
    meldi.stop()
    meldi.start()
    status = elw.get("/api/verwaltung/status").json()
    assert status["einsatz_laeuft"] is False and status["angemeldet"] is True
    assert melder.get("/api/auth/me").status_code == 401
    assert meldi.client().post("/api/auth/login", json=daten).status_code == 403

    meldi.stop()
    spuren = [elw.cookies.get("meldi_session"), "Geheim 2026"]
    for datei in (p for p in meldi.data_dir.rglob("*") if p.is_file()):
        assert not [s for s in spuren if s.encode() in datei.read_bytes()], datei.name
    assert not [s for s in spuren if s in meldi.log()]


def test_fehlender_ordner_beim_start_wartet_und_setzt_von_selbst_fort(meldi):
    meldi.start()
    elw = meldi.elw()
    kennung = meldi.anlegen(elw, "Brand A")
    ordner = meldi.ordner_von(elw, kennung)
    melder, _ = meldi.melder(elw)
    meldi.stop()
    weg = meldi.nas.parent / "noch-nicht-da"
    ordner.rename(weg)

    meldi.start()
    assert meldi.status()["einsatz_laeuft"] is False
    for client in (melder, elw):
        r = client.get("/api/auth/me")
        assert r.status_code == 503 and r.json() == {"detail": WARTET}
    daten = elw.get("/api/verwaltung/einsaetze").json()
    assert (daten["aktiv"], daten["hinweis"]) == (None, "ordner_fehlt")
    assert not ordner.exists()  # nie selbst anlegen, sonst läge die Akte nicht auf der NAS

    weg.rename(ordner)
    warte(lambda: (s := meldi.status()) is not None and s["einsatz_laeuft"], "der Einsatz läuft von selbst weiter")
    assert melder.get("/api/auth/me").json()["einsatz"] == "Brand A"
    assert elw.get("/api/auth/me").status_code == 200
    assert elw.get("/api/verwaltung/einsaetze").json()["hinweis"] == ""


def test_beschaedigte_datenbank_startet_ohne_einsatz_und_ein_anderer_laesst_sich_starten(meldi):
    meldi.start()
    elw = meldi.elw()
    a = meldi.anlegen(elw, "Brand A")
    b = meldi.anlegen(elw, "Brand B")
    meldi.stop()
    verzeichnis = meldi.data_dir / "einsaetze" / b

    def datenbank_geloescht() -> bool:
        # Freier Port heißt noch nicht freie Datei: Windows schließt die Handles eines beendeten Prozesses nacheinander.
        try:
            for datei in verzeichnis.glob("meldi.db*"):
                datei.unlink()
        except PermissionError:
            return False
        return True

    warte(datenbank_geloescht, f"die Datenbank in {verzeichnis} ist nicht mehr gesperrt und gelöscht")
    (verzeichnis / "meldi.db").write_bytes(b"das ist keine Datenbank " * 500)

    meldi.start()
    assert meldi.status()["einsatz_laeuft"] is False
    daten = elw.get("/api/verwaltung/einsaetze").json()
    assert (daten["aktiv"], daten["hinweis"]) == (None, "start_fehlgeschlagen")

    meldi.fortsetzen(elw, a)
    assert elw.get("/api/auth/me").json()["einsatz"] == "Brand A"
    assert elw.get("/api/verwaltung/einsaetze").json()["hinweis"] == ""


def test_in_neuem_ordner_fortsetzen_baut_die_ablage_beim_neustart_auf(meldi):
    meldi.start()
    elw = meldi.elw()
    a = meldi.anlegen(elw, "Brand A")
    _sende(elw, "Nachricht aus A")
    alt = meldi.ordner_von(elw, a)
    meldi.wechsle(elw, "beenden")
    shutil.rmtree(alt)

    r = elw.post(f"/api/verwaltung/einsaetze/{a}/fortsetzen", json={})
    assert r.status_code == 409, r.text
    meldi.fortsetzen(elw, a, neuer_ordner=True)
    neu = meldi.ordner_von(elw, a)
    assert [p.read_text(encoding="utf-8").count("Nachricht aus A") > 0 for p in neu.rglob("nachricht.txt")] == [True]
    assert ["ablage_neu_aufgebaut" in p.read_text(encoding="utf-8") for p in neu.rglob("protokoll.jsonl")] == [True]
    assert _inhalte(elw) == ["Nachricht aus A"]
    stand = meldi.data_dir / "server.json"
    warte(
        lambda: json.loads(stand.read_text(encoding="utf-8")) == {"kennung": a, "neu_aufbauen": False},
        "neu_aufbauen ist nach dem Start gelöscht",
    )


def _starte_vergeblich(meldi: Meldi) -> str:
    """Erwartet Meldung und Exitcode 1. Gibt die Ausgabe zurück."""
    lauf = subprocess.run(
        meldi.kommando(),
        cwd=BACKEND_DIR,
        env=meldi.umgebung(),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        timeout=FRIST,
    )
    assert lauf.returncode == 1, lauf.stdout + lauf.stderr
    return lauf.stdout + lauf.stderr


def test_zweiter_start_endet_mit_1_und_sigterm_beendet_auch_den_server(meldi):
    meldi.start()
    ausgabe = _starte_vergeblich(meldi)
    assert "Meldi läuft auf diesem Rechner schon (Startfenster oder »meldi server«)." in ausgabe
    assert meldi.status() is not None  # der erste läuft weiter

    if sys.platform != "win32":  # SIGTERM und SIGINT gibt es so nur dort
        for zeichen in (signal.SIGTERM, signal.SIGINT):
            meldi.prozess.send_signal(zeichen)
            assert meldi.prozess.wait(30) == 0, meldi.log()[-3000:]
            assert meldi.status() is None
            with pytest.raises(ProcessLookupError):  # kein Kind übrig
                os.killpg(meldi.prozess.pid, 0)
            if zeichen == signal.SIGTERM:
                meldi.start()


@pytest.mark.parametrize(
    ("werte", "meldung"),
    [
        pytest.param(
            {"hauptordner": "relativ/pfad"},
            "einstellungen.json im Datenordner: hauptordner: Erwartet wird ein vollständiger Pfad.",
            id="relativ",
        ),
        pytest.param(
            {"hauptordner": 5},
            "einstellungen.json im Datenordner: hauptordner: Erwartet wird ein vollständiger Pfad.",
            id="keine-zeichenkette",
        ),
        pytest.param({"port": "acht"}, "port: Erwartet wird eine Zahl von 1 bis 65535.", id="proxyfehler"),
    ],
)
def test_unbrauchbare_einstellung_meldung_und_exitcode_1(meldi, werte, meldung):
    meldi.schreibe_einstellungen(**werte)
    assert meldung in _starte_vergeblich(meldi)


def test_antwortet_schon_ein_server_auf_der_adresse_exitcode_1(meldi):
    class Fremd(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            inhalt = b'{"ok": true}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(inhalt)))
            self.end_headers()
            self.wfile.write(inhalt)

        def log_message(self, *_) -> None:
            pass

    fremd = ThreadingHTTPServer(("127.0.0.1", meldi.port), Fremd)
    faden = threading.Thread(target=fremd.serve_forever, daemon=True)
    faden.start()
    try:
        ausgabe = _starte_vergeblich(meldi)
    finally:
        fremd.shutdown()
        fremd.server_close()
    assert f"Auf {meldi.url}" in ausgabe and "antwortet schon ein Server." in ausgabe
