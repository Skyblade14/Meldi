"""Einsätze im Browser verwalten (`/api/verwaltung/`), über die HTTP-Schnittstelle.

Der Server wechselt den Einsatz nur per Neustart. `Betrieb` stellt die Aufsicht nach: Er liest `server.json`, setzt
die Umgebung wie für den Kindprozess und baut eine neue App. Den echten Prozess prüft `test_server_modus.py`.
"""

import hashlib
import json
import logging
import re
import shutil
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import passwort as elw_passwort
from app.config import get_settings
from app.db import get_engine, new_session, utcnow
from app.main import create_app
from app.models import Anmeldung, Rolle
from app.starter import ordner as ordner_modul
from tests.conftest import code, login_daten

PASSWORT = "Löschzug-Geheim 2026"
NEUES = "Tanklöschfahrzeug 44"
FALSCH = "Falsch-Vertraulich 77"
NACHRICHT = {"an": "ELW", "inhalt": "Lage stabil"}
COOKIE = "meldi_session"

NUR_STARTFENSTER = "Die Einsätze verwaltet auf diesem Rechner das Startfenster."
WECHSEL_LAEUFT = "Es läuft schon ein Einsatzwechsel. Bitte kurz warten."
LAEUFT_SCHON = "Dieser Einsatz läuft schon."
KEINER_LAEUFT = "Es läuft kein Einsatz."
NICHT_GEFUNDEN = "Einsatz nicht gefunden"
ORDNER_NICHT_DA = "Der Ordner dieses Einsatzes ist nicht erreichbar."
DB_FEHLT = "Die Datenbank dieses Einsatzes fehlt auf diesem Rechner."
HAUPTORDNER_WEG = "Der Hauptordner ist nicht erreichbar. NAS prüfen oder lokal anlegen."
NICHT_BESCHREIBBAR = "Der Ordner lässt sich nicht anlegen oder beschreiben."
GEWECHSELT = "Der Einsatz wurde gewechselt. Die Seite lädt neu."
WARTET = "Meldi wartet auf den Einsatzordner. Bitte kurz warten oder im ELW prüfen."
KEIN_EINSATZ_SERVER = "Es läuft kein Einsatz. Das ELW startet ihn unter »Einsätze«."


def aendernde_aufrufe(kennung: str = "0" * 32) -> list[tuple[str, str, dict | None]]:
    """Alle Endpunkte der Verwaltung außer `status` und `anmelden`."""
    return [
        ("GET", "/api/verwaltung/einsaetze", None),
        ("POST", "/api/verwaltung/einsaetze", {"bezeichnung": "Unerlaubt"}),
        ("POST", f"/api/verwaltung/einsaetze/{kennung}/fortsetzen", {}),
        ("POST", "/api/verwaltung/beenden", None),
        ("POST", "/api/verwaltung/abmelden", None),
    ]


class Betrieb:
    """Die Aufsicht im Kleinen: je `starte()` ein neuer Serverprozess mit dem Stand aus `server.json`."""

    def __init__(self, data_dir: Path, nas: Path, monkeypatch) -> None:
        self.data_dir, self.nas = data_dir, nas
        self._env = monkeypatch
        self._haupt: TestClient | None = None
        self.app = None
        self.neustarts: list[int] = []

    def stand(self) -> dict:
        datei = self.data_dir / "server.json"
        if not datei.is_file():
            return {"kennung": None, "neu_aufbauen": False}
        return json.loads(datei.read_text(encoding="utf-8"))

    def starte(self, hinweis: str = "") -> None:
        self.stoppe()
        stand = self.stand()
        # Mit Hinweis startet die Aufsicht ohne Einsatz, auch wenn `server.json` einen nennt.
        kennung = None if hinweis else stand["kennung"]
        einsatz = None
        if kennung:
            einsatz = next(e for e in ordner_modul.bekannte_einsaetze(self.data_dir) if e.kennung == kennung)
        ablage = einsatz.ordner if einsatz else self.data_dir / "ohne-einsatz" / "ablage"
        for name, wert in {
            "MELDI_VERWALTUNG": "true",
            "MELDI_VERWALTUNG_HINWEIS": hinweis,
            "MELDI_EINSATZ_KENNUNG": kennung or "",
            "MELDI_EINSATZ_BEZEICHNUNG": einsatz.bezeichnung if einsatz else "",
            "MELDI_ABLAGE_DIR": str(ablage),
            "MELDI_ABLAGE_NEU_AUFBAUEN": "true" if einsatz and stand["neu_aufbauen"] else "false",
        }.items():
            self._env.setenv(name, wert)
        get_settings.cache_clear()
        self.app = create_app()
        self.neustarts = []
        self.app.state.neustart = lambda: self.neustarts.append(1)
        haupt = TestClient(self.app)
        haupt.__enter__()
        self._haupt = haupt

    def stoppe(self) -> None:
        if self._haupt is not None:
            haupt, self._haupt = self._haupt, None
            haupt.__exit__(None, None, None)
            get_engine().dispose()  # sonst ließen sich die Dateien unter Windows nicht löschen

    def client(self, wie: TestClient | None = None) -> TestClient:
        """Neuer Browser. Mit `wie` trägt er dessen Cookie, wie ein offener Browser nach dem Neustart."""
        c = TestClient(self.app)
        if wie is not None:
            # Unter derselben Domain wie ein Cookie vom Server, damit ein Löschen durch den Server auch dieses trifft
            c.cookies.set(COOKIE, wie.cookies.get(COOKIE), domain="testserver.local")
        return c

    def elw(self, name: str = "Erika ELW") -> TestClient:
        c = self.client()
        r = verwaltung_anmelden(c, name=name)
        assert r.status_code == 200, r.text
        return c

    def neu_als(self, c: TestClient) -> TestClient:
        """Neustart des Servers, derselbe Browser."""
        self.starte()
        return self.client(c)

    def mit_einsatz(self, bezeichnung: str = "Brand A") -> tuple[TestClient, str]:
        """Server läuft mit einem neu angelegten Einsatz, das ELW ist in der Verwaltung angemeldet."""
        self.starte()
        c = self.elw()
        kennung = anlegen(c, bezeichnung)
        return self.neu_als(c), kennung

    def wechsle_zu_neuem(self, c: TestClient, bezeichnung: str) -> tuple[TestClient, str]:
        kennung = anlegen(c, bezeichnung)
        return self.neu_als(c), kennung

    def fortsetzen(self, c: TestClient, kennung: str, **body) -> TestClient:
        r = c.post(f"/api/verwaltung/einsaetze/{kennung}/fortsetzen", json=body)
        assert r.status_code == 202, r.text
        return self.neu_als(c)

    def beenden(self, c: TestClient) -> TestClient:
        r = c.post("/api/verwaltung/beenden")
        assert r.status_code == 202, r.text
        return self.neu_als(c)

    def ordner_von(self, c: TestClient, kennung: str) -> Path:
        return Path(eintrag(c, kennung)["ordner"])

    def angelegte_ordner(self) -> list[Path]:
        akten = self.data_dir / "akten"
        return [p for basis in (self.nas, akten) if basis.is_dir() for p in basis.iterdir()]


def verwaltung_anmelden(c: TestClient, passwort: str = PASSWORT, name: str = "Erika ELW", funktion: str = "ELW"):
    return c.post("/api/verwaltung/anmelden", json={"name": name, "funktion": funktion, "passwort": passwort})


def status(c: TestClient) -> dict:
    r = c.get("/api/verwaltung/status")
    assert r.status_code == 200, r.text
    return r.json()


def liste(c: TestClient) -> dict:
    r = c.get("/api/verwaltung/einsaetze")
    assert r.status_code == 200, r.text
    return r.json()


def eintrag(c: TestClient, kennung: str) -> dict:
    return next(e for e in liste(c)["einsaetze"] if e["kennung"] == kennung)


def anlegen(c: TestClient, bezeichnung: str, **extra) -> str:
    r = c.post("/api/verwaltung/einsaetze", json={"bezeichnung": bezeichnung, **extra})
    assert r.status_code == 202, r.text
    return r.json()["kennung"]


def abgewiesen(antwort, code_: int, detail: str) -> None:
    assert antwort.status_code == code_, antwort.text
    assert antwort.json() == {"detail": detail}


def sitzungen(data_dir: Path) -> list[dict]:
    datei = data_dir / "elw-sitzungen.json"
    return json.loads(datei.read_text(encoding="utf-8")) if datei.is_file() else []


def token_hash(c: TestClient) -> str:
    return hashlib.sha256(c.cookies.get(COOKIE).encode()).hexdigest()


@pytest.fixture
def betrieb(tmp_path, monkeypatch):
    data_dir, nas = tmp_path / "daten", tmp_path / "nas"
    data_dir.mkdir()
    nas.mkdir()
    (data_dir / "einstellungen.json").write_text(json.dumps({"hauptordner": str(nas)}), encoding="utf-8")
    monkeypatch.setenv("MELDI_DATA_DIR", str(data_dir))
    elw_passwort.setze(data_dir, PASSWORT)
    b = Betrieb(data_dir, nas, monkeypatch)
    yield b
    b.stoppe()
    get_settings.cache_clear()


# --- Ohne Einsatz: Status und Anmeldung ---


def test_status_ohne_einsatz_und_ohne_anmeldung_nennt_nur_vier_werte(betrieb):
    betrieb.starte()
    antwort = status(betrieb.client())
    start_id = antwort.pop("start_id")
    assert re.fullmatch(r"[0-9a-f]{16}", start_id)
    assert antwort == {"aktiv": True, "einsatz_laeuft": False, "angemeldet": False}
    betrieb.starte()
    assert status(betrieb.client())["start_id"] != start_id


def test_anmelden_ohne_einsatz_setzt_das_cookie_und_oeffnet_die_leere_liste(betrieb):
    betrieb.starte()
    c = betrieb.client()
    r = verwaltung_anmelden(c, name="Erika ELW", funktion="S2")
    assert r.status_code == 200, r.text
    assert r.json() == {"name": "Erika ELW", "funktion": "S2"}
    cookie = r.headers["set-cookie"].lower()
    assert cookie.startswith(f"{COOKIE}=") and "httponly" in cookie and "samesite=strict" in cookie
    assert status(c)["angemeldet"] is True
    daten = liste(c)
    assert (daten["aktiv"], daten["hinweis"], daten["einsaetze"]) == (None, "", [])
    assert daten["start_id"] == status(c)["start_id"]
    assert daten["hauptordner"] == {"pfad": str(betrieb.nas), "erreichbar": True}
    assert not (betrieb.data_dir / "meldi.db").exists()  # nie die Entwicklungsdatenbank


@pytest.mark.parametrize("laeuft", [False, True], ids=["ohne-einsatz", "mit-einsatz"])
def test_falsches_und_gesperrtes_passwort_wie_bei_der_anmeldung(betrieb, laeuft):
    if laeuft:
        betrieb.mit_einsatz()
    else:
        betrieb.starte()
    c = betrieb.client()
    for _ in range(5):
        r = verwaltung_anmelden(c, FALSCH)
        abgewiesen(r, 403, "Das ELW-Passwort ist falsch.")
        assert "set-cookie" not in r.headers
    r = verwaltung_anmelden(c)
    abgewiesen(r, 429, "Zu viele Versuche. Bitte in einer Minute erneut versuchen.")
    assert c.get("/api/verwaltung/einsaetze").status_code == 401


def test_anmelden_ohne_gesetztes_passwort_403(betrieb):
    (betrieb.data_dir / "elw-passwort.json").unlink()
    betrieb.starte()
    abgewiesen(
        verwaltung_anmelden(betrieb.client()),
        403,
        "Es ist noch kein ELW-Passwort gesetzt. Am Server mit »meldi passwort« oder im Startfenster setzen.",
    )


def test_anmelden_in_der_verwaltung_meldet_auch_im_laufenden_einsatz_an(betrieb):
    betrieb.mit_einsatz("Brand A")
    c = betrieb.client()
    assert c.post("/api/auth/login", json=login_daten("Max", "melder", "EA Brand")).status_code == 200
    assert verwaltung_anmelden(c, name="Platz Zwei").status_code == 200
    me = c.get("/api/auth/me").json()
    assert (me["name"], me["rolle"], me["funktion"], me["einsatz"]) == ("Platz Zwei", "elw", "ELW", "Brand A")
    with new_session() as db:
        beendet = {a.user.name: a.abgemeldet_at is not None for a in db.query(Anmeldung).all()}
    assert beendet["Max"] is True and beendet["Platz Zwei"] is False  # die bisherige Anmeldung endet


def test_elw_per_code_darf_die_verwaltung(betrieb):
    betrieb.mit_einsatz()
    c = betrieb.client()
    assert c.post("/api/auth/login", json=login_daten("Start", "elw", "ELW")).status_code == 200
    assert c.get("/api/verwaltung/einsaetze").status_code == 200
    assert status(c)["angemeldet"] is True


# --- Anlegen ---


def test_anlegen_legt_den_ordner_im_hauptordner_an_und_merkt_den_einsatz(betrieb):
    betrieb.starte()
    c = betrieb.elw()
    vor = datetime.now()
    r = c.post("/api/verwaltung/einsaetze", json={"bezeichnung": "Brand A"})
    nach = datetime.now()
    assert r.status_code == 202, r.text
    kennung = r.json()["kennung"]
    assert re.fullmatch(r"[0-9a-f]{32}", kennung)
    assert r.json() == {"kennung": kennung, "start_id": status(c)["start_id"]}
    assert betrieb.neustarts == [1]
    ordner = list(betrieb.nas.iterdir())
    assert len(ordner) == 1
    assert ordner[0].name in {f"{t:%Y-%m-%d_%H%M}_Brand-A" for t in (vor, nach)}  # Ortszeit
    datei = json.loads((ordner[0] / "meldi-einsatz.json").read_text(encoding="utf-8"))
    assert (datei["kennung"], datei["bezeichnung"]) == (kennung, "Brand A")
    assert betrieb.stand() == {"kennung": kennung, "neu_aufbauen": False}
    assert not (betrieb.data_dir / "akten").exists()

    c = betrieb.neu_als(c)
    assert status(c)["einsatz_laeuft"] is True and status(c)["angemeldet"] is True
    me = c.get("/api/auth/me").json()
    assert (me["einsatz"], me["rolle"], me["name"]) == ("Brand A", "elw", "Erika ELW")


def test_gleicher_name_in_derselben_minute_bekommt_eine_nummer(betrieb):
    betrieb.starte()
    c = betrieb.elw()
    jetzt = datetime.now()
    belegt = [betrieb.nas / f"{jetzt + timedelta(minutes=m):%Y-%m-%d_%H%M}_Brand-A" for m in (0, 1)]
    for p in belegt:
        p.mkdir()
    kennung = anlegen(c, "Brand A")
    neu = [p for p in betrieb.nas.iterdir() if p not in belegt]
    assert len(neu) == 1 and neu[0].name in {f"{p.name}_2" for p in belegt}
    assert json.loads((neu[0] / "meldi-einsatz.json").read_text(encoding="utf-8"))["kennung"] == kennung
    assert [list(p.iterdir()) for p in belegt] == [[], []]


@pytest.mark.parametrize("bezeichnung", ["", "   ", "Brand\nB", "x" * 201], ids=["leer", "leerzeichen", "zweizeilig", "201"])
def test_ungueltiger_einsatzname_422_und_die_verwaltung_bleibt_frei(betrieb, bezeichnung):
    betrieb.starte()
    c = betrieb.elw()
    assert c.post("/api/verwaltung/einsaetze", json={"bezeichnung": bezeichnung}).status_code == 422
    assert betrieb.neustarts == [] and betrieb.angelegte_ordner() == []
    anlegen(c, "x" * 200)


def test_liste_nennt_je_einsatz_name_anzahl_und_ordner_zuletzt_verwendete_zuerst(betrieb):
    c, a = betrieb.mit_einsatz("Brand A")
    for _ in range(2):
        assert c.post("/api/messages", json=NACHRICHT).status_code == 201
    c, b = betrieb.wechsle_zu_neuem(c, "Brand B")
    daten = liste(c)
    assert daten["aktiv"] == b
    assert [e["kennung"] for e in daten["einsaetze"]] == [b, a]
    alt = daten["einsaetze"][1]
    assert set(alt) == {"kennung", "bezeichnung", "beginn", "nachrichten", "ordner", "ordner_fehlt", "zuletzt"}
    assert (alt["bezeichnung"], alt["nachrichten"], alt["ordner_fehlt"]) == ("Brand A", 2, False)
    assert Path(alt["ordner"]).parent == betrieb.nas and alt["beginn"] and alt["zuletzt"]
    assert daten["einsaetze"][0]["nachrichten"] == 0

    shutil.rmtree(alt["ordner"])
    assert eintrag(c, a)["ordner_fehlt"] is True
    assert eintrag(c, b)["ordner_fehlt"] is False


# --- Rechte, Serverbetrieb, Fehlertabelle ---


@pytest.mark.parametrize("rolle", ["melder", "beobachter", "ohne"])
def test_verwaltung_nur_fuer_elw_personal(betrieb, rolle):
    _, kennung = betrieb.mit_einsatz("Geheimname")
    c = betrieb.client()
    if rolle != "ohne":
        daten = login_daten("Person", rolle, "EA Brand" if rolle == "melder" else None)
        assert c.post("/api/auth/login", json=daten).status_code == 200
    stand = betrieb.stand()
    for methode, pfad, body in aendernde_aufrufe(kennung):
        r = c.request(methode, pfad, json=body)
        assert r.status_code == (401 if rolle == "ohne" else 403), (methode, pfad, r.text)
    assert betrieb.neustarts == [] and betrieb.stand() == stand
    assert len(betrieb.angelegte_ordner()) == 1
    antwort = c.get("/api/verwaltung/status")
    assert set(antwort.json()) == {"aktiv", "einsatz_laeuft", "angemeldet", "start_id"}
    assert "Geheimname" not in antwort.text and "Person" not in antwort.text and "Erika" not in antwort.text


def test_mit_dem_startfenster_ist_die_verwaltung_abgeschaltet(elw):
    elw_passwort.setze(get_settings().data_dir, PASSWORT)
    assert status(elw) == {"aktiv": False, "einsatz_laeuft": False, "angemeldet": False, "start_id": ""}
    for methode, pfad, body in aendernde_aufrufe():
        abgewiesen(elw.request(methode, pfad, json=body), 409, NUR_STARTFENSTER)
    r = verwaltung_anmelden(elw)
    abgewiesen(r, 409, NUR_STARTFENSTER)
    assert "set-cookie" not in r.headers
    assert elw.get("/api/auth/me").json()["name"] == "ELW"  # nichts abgemeldet
    r = elw.post("/api/auth/login", json={"name": "Zwei", "rolle": "elw", "funktion": "ELW", "passwort": PASSWORT})
    assert r.status_code == 200, r.text
    data_dir = get_settings().data_dir
    assert not (data_dir / "elw-sitzungen.json").exists() and not (data_dir / "server.json").exists()


@pytest.mark.parametrize("rolle", ["melder", "ohne"])
def test_mit_dem_startfenster_kommt_die_rechtepruefung_zuerst(melder, app, rolle):
    c = melder if rolle == "melder" else TestClient(app)
    assert status(c)["aktiv"] is False
    for methode, pfad, body in aendernde_aufrufe():
        assert c.request(methode, pfad, json=body).status_code == (401 if rolle == "ohne" else 403), pfad


def test_laufender_und_unbekannter_einsatz_und_beenden_ohne_einsatz(betrieb):
    betrieb.starte()
    c = betrieb.elw()
    abgewiesen(c.post("/api/verwaltung/beenden"), 409, KEINER_LAEUFT)
    for unbekannt in ("0" * 32, "kein-einsatz"):
        abgewiesen(c.post(f"/api/verwaltung/einsaetze/{unbekannt}/fortsetzen", json={}), 404, NICHT_GEFUNDEN)
    c, a = betrieb.wechsle_zu_neuem(c, "Brand A")  # die Fehler haben die Verwaltung nicht belegt
    abgewiesen(c.post(f"/api/verwaltung/einsaetze/{a}/fortsetzen", json={}), 409, LAEUFT_SCHON)
    assert betrieb.neustarts == []


def test_nach_einem_angenommenen_wechsel_409_bis_zum_neustart(betrieb):
    betrieb.starte()
    c = betrieb.elw()
    anlegen(c, "Brand A")
    abgewiesen(c.post("/api/verwaltung/einsaetze", json={"bezeichnung": "Brand B"}), 409, WECHSEL_LAEUFT)
    assert betrieb.neustarts == [1] and len(betrieb.angelegte_ordner()) == 1


def test_zwei_gleichzeitige_wechsel_einer_202_der_andere_409(betrieb):
    betrieb.starte()
    erster = betrieb.elw()
    zweiter = betrieb.client(erster)
    start = threading.Barrier(2)

    def lege_an(c: TestClient):
        start.wait()
        return c.post("/api/verwaltung/einsaetze", json={"bezeichnung": "Gleichzeitig"})

    with ThreadPoolExecutor(2) as pool:
        antworten = sorted(pool.map(lege_an, [erster, zweiter]), key=lambda r: r.status_code)
    assert [r.status_code for r in antworten] == [202, 409], [r.text for r in antworten]
    assert antworten[1].json() == {"detail": WECHSEL_LAEUFT}
    assert betrieb.neustarts == [1] and len(betrieb.angelegte_ordner()) == 1


# --- Hauptordner und Ordner alter Einsätze ---


def test_ohne_erreichbaren_hauptordner_503_und_nichts_wird_angelegt(betrieb):
    betrieb.starte()
    c = betrieb.elw()
    betrieb.nas.rmdir()
    assert liste(c)["hauptordner"] == {"pfad": str(betrieb.nas), "erreichbar": False}
    abgewiesen(c.post("/api/verwaltung/einsaetze", json={"bezeichnung": "Brand A"}), 503, HAUPTORDNER_WEG)
    assert not betrieb.nas.exists() and betrieb.angelegte_ordner() == []
    assert liste(c)["einsaetze"] == [] and betrieb.neustarts == []
    assert betrieb.stand()["kennung"] is None

    kennung = anlegen(c, "Brand A", lokal=True)
    ordner = list((betrieb.data_dir / "akten").iterdir())
    assert len(ordner) == 1 and ordner[0].name.endswith("_Brand-A")
    assert json.loads((ordner[0] / "meldi-einsatz.json").read_text(encoding="utf-8"))["kennung"] == kennung
    assert not betrieb.nas.exists()


def test_ohne_eingestellten_hauptordner_liegt_der_einsatz_unter_akten(betrieb):
    (betrieb.data_dir / "einstellungen.json").write_text("{}", encoding="utf-8")
    betrieb.starte()
    c = betrieb.elw()
    assert liste(c)["hauptordner"]["pfad"] is None
    anlegen(c, "Brand A")
    assert [p.name.endswith("_Brand-A") for p in (betrieb.data_dir / "akten").iterdir()] == [True]
    assert list(betrieb.nas.iterdir()) == []


def test_nicht_beschreibbarer_ordner_503(betrieb):
    betrieb.starte()
    c = betrieb.elw()
    sperre = betrieb.data_dir / "akten"
    sperre.write_bytes(b"")  # eine Datei, wo der Ordner hin soll
    abgewiesen(
        c.post("/api/verwaltung/einsaetze", json={"bezeichnung": "Brand A", "lokal": True}), 503, NICHT_BESCHREIBBAR
    )
    assert betrieb.neustarts == [] and betrieb.stand()["kennung"] is None
    sperre.unlink()
    anlegen(c, "Brand A", lokal=True)  # nach einem Fehler ist die Verwaltung wieder frei


def _einsatz_mit_nachricht_und_neuem_einsatz(betrieb: Betrieb) -> tuple[TestClient, str, Path]:
    """Einsatz A mit einer Nachricht, danach läuft B. Gibt (ELW, Kennung A, Ordner A) zurück."""
    c, a = betrieb.mit_einsatz("Brand A")
    r = c.post("/api/messages", json={"an": "ELW", "inhalt": "Nachricht aus A"})
    assert r.status_code == 201, r.text
    ordner = betrieb.ordner_von(c, a)
    c, _ = betrieb.wechsle_zu_neuem(c, "Brand B")
    return c, a, ordner


def _fortsetzen_url(kennung: str) -> str:
    return f"/api/verwaltung/einsaetze/{kennung}/fortsetzen"


def test_fehlender_ordner_409_ohne_neuer_ordner(betrieb):
    c, a, ordner = _einsatz_mit_nachricht_und_neuem_einsatz(betrieb)
    shutil.rmtree(ordner)
    stand = betrieb.stand()
    abgewiesen(c.post(_fortsetzen_url(a), json={}), 409, ORDNER_NICHT_DA)
    assert not ordner.exists() and betrieb.stand() == stand and betrieb.neustarts == []


def test_in_neuem_ordner_fortsetzen_schreibt_nachrichten_und_protokoll_neu(betrieb):
    c, a, alt = _einsatz_mit_nachricht_und_neuem_einsatz(betrieb)
    shutil.rmtree(alt)
    r = c.post(_fortsetzen_url(a), json={"neuer_ordner": True})
    assert r.status_code == 202, r.text
    assert r.json()["kennung"] == a
    assert betrieb.stand() == {"kennung": a, "neu_aufbauen": True}
    c = betrieb.neu_als(c)
    neu = betrieb.ordner_von(c, a)
    assert neu.parent == betrieb.nas and neu.is_dir()
    assert json.loads((neu / "meldi-einsatz.json").read_text(encoding="utf-8"))["kennung"] == a
    texte = [p.read_text(encoding="utf-8") for p in neu.rglob("nachricht.txt")]
    assert len(texte) == 1 and "Nachricht aus A" in texte[0]
    protokoll = [p.read_text(encoding="utf-8") for p in neu.rglob("protokoll.jsonl")]
    assert len(protokoll) == 1
    assert [json.loads(z)["aktion"] for z in protokoll[0].splitlines()] == ["erstellt", "ablage_neu_aufgebaut"]
    assert [n["inhalt"] for n in c.get("/api/messages").json()] == ["Nachricht aus A"]


def test_neuer_ordner_obwohl_der_alte_da_ist_setzt_normal_fort(betrieb):
    c, a, ordner = _einsatz_mit_nachricht_und_neuem_einsatz(betrieb)
    anzahl = len(betrieb.angelegte_ordner())
    r = c.post(_fortsetzen_url(a), json={"neuer_ordner": True})
    assert r.status_code == 202, r.text
    assert betrieb.stand() == {"kennung": a, "neu_aufbauen": False}
    assert len(betrieb.angelegte_ordner()) == anzahl
    c = betrieb.neu_als(c)
    assert betrieb.ordner_von(c, a) == ordner


def test_neuer_ordner_bei_fehlendem_hauptordner_nur_lokal(betrieb):
    c, a, _ = _einsatz_mit_nachricht_und_neuem_einsatz(betrieb)
    c = betrieb.beenden(c)  # sonst läge die Ablage von B im Ordner, der gleich verschwindet
    shutil.rmtree(betrieb.nas)
    abgewiesen(c.post(_fortsetzen_url(a), json={"neuer_ordner": True}), 503, HAUPTORDNER_WEG)
    assert not betrieb.nas.exists() and betrieb.neustarts == []
    c = betrieb.fortsetzen(c, a, neuer_ordner=True, lokal=True)
    assert betrieb.ordner_von(c, a).parent == betrieb.data_dir / "akten"
    assert not betrieb.nas.exists()


def test_fehlende_lokale_datenbank_409(betrieb):
    c, a, _ = _einsatz_mit_nachricht_und_neuem_einsatz(betrieb)
    for datei in (betrieb.data_dir / "einsaetze" / a).glob("meldi.db*"):
        datei.unlink()
    stand = betrieb.stand()
    abgewiesen(c.post(_fortsetzen_url(a), json={}), 409, DB_FEHLT)
    assert betrieb.stand() == stand and betrieb.neustarts == []
    assert not (betrieb.data_dir / "einsaetze" / a / "meldi.db").exists()


# --- Beenden und Fortsetzen ---


def test_beenden_sperrt_die_codes_bis_zum_fortsetzen_und_das_elw_bleibt_angemeldet(betrieb):
    c, a = betrieb.mit_einsatz("Brand A")
    alter_code = code("melder")
    anfrage = {"name": "Max", "rolle": "melder", "funktion": "EA Brand", "zugang": alter_code}
    melder = betrieb.client()
    assert melder.post("/api/auth/login", json=anfrage).status_code == 200

    r = c.post("/api/verwaltung/beenden")
    assert r.status_code == 202, r.text
    assert r.json() == {"kennung": None, "start_id": status(c)["start_id"]}
    assert betrieb.neustarts == [1]
    assert betrieb.stand() == {"kennung": None, "neu_aufbauen": False}
    verbindung = sqlite3.connect(betrieb.data_dir / "einsaetze" / a / "meldi.db")
    try:
        assert verbindung.execute("SELECT ende FROM einsatz").fetchall() == [(None,)]
    finally:
        verbindung.close()

    c = betrieb.neu_als(c)
    assert status(c)["einsatz_laeuft"] is False and status(c)["angemeldet"] is True
    assert (liste(c)["aktiv"], [e["kennung"] for e in liste(c)["einsaetze"]]) == (None, [a])
    abgewiesen(betrieb.client().post("/api/auth/login", json=anfrage), 403, KEIN_EINSATZ_SERVER)
    funktionen = betrieb.client().get("/api/auth/funktionen", headers={"X-Meldi-Zugang": alter_code})
    abgewiesen(funktionen, 403, KEIN_EINSATZ_SERVER)
    passwort = {"name": "Zwei", "rolle": "elw", "funktion": "ELW", "passwort": PASSWORT}
    abgewiesen(betrieb.client().post("/api/auth/login", json=passwort), 403, KEIN_EINSATZ_SERVER)
    assert betrieb.client(melder).get("/api/auth/me").status_code == 401
    assert c.get("/api/auth/me").status_code == 401

    c = betrieb.fortsetzen(c, a)
    assert c.get("/api/auth/me").json()["einsatz"] == "Brand A"
    assert betrieb.client().post("/api/auth/login", json=anfrage).status_code == 200


# --- Anmeldungen über den Wechsel ---


@pytest.mark.parametrize("weg", ["/api/verwaltung/anmelden", "/api/auth/login"])
def test_elw_mit_passwort_bleibt_beim_wechsel_angemeldet_alle_anderen_nicht(betrieb, weg):
    c, _ = betrieb.mit_einsatz("Brand A")
    uid_a = c.get("/api/auth/me").json()["einsatz_uid"]
    platz = betrieb.client()
    daten = {"name": "Platz Zwei", "funktion": "S2", "passwort": PASSWORT}
    if weg == "/api/auth/login":
        daten["rolle"] = "elw"
    assert platz.post(weg, json=daten).status_code == 200
    code_a = code("melder")
    melder, beobachter, per_code = betrieb.client(), betrieb.client(), betrieb.client()
    assert melder.post("/api/auth/login", json=login_daten("Max", "melder", "EA Brand")).status_code == 200
    assert beobachter.post("/api/auth/login", json=login_daten("Bea", "beobachter")).status_code == 200
    assert per_code.post("/api/auth/login", json=login_daten("Start", "elw", "ELW")).status_code == 200

    betrieb.wechsle_zu_neuem(c, "Brand B")
    me = betrieb.client(platz).get("/api/auth/me")
    assert me.status_code == 200, me.text
    me = me.json()
    assert (me["name"], me["rolle"], me["funktion"], me["einsatz"]) == ("Platz Zwei", "elw", "S2", "Brand B")
    assert me["einsatz_uid"] != uid_a
    for anderer in (melder, beobachter, per_code):  # nur Anmeldungen per Passwort werden gemerkt
        assert betrieb.client(anderer).get("/api/auth/me").status_code == 401
    alt = {"name": "Max", "rolle": "melder", "funktion": "EA Brand", "zugang": code_a}
    assert betrieb.client().post("/api/auth/login", json=alt).status_code == 403

    sitzung = next(s for s in sitzungen(betrieb.data_dir) if s["token_hash"] == token_hash(platz))
    with new_session() as db:
        zeile = db.query(Anmeldung).filter(Anmeldung.token_hash == token_hash(platz)).one()
        assert zeile.rolle == Rolle.ELW and zeile.abgemeldet_at is None
        assert zeile.passwort_stand == sitzung["stand"] == elw_passwort.stand(betrieb.data_dir)
        assert zeile.gueltig_bis == datetime.fromisoformat(sitzung["gueltig_bis"])


def test_neues_passwort_sperrt_die_verwaltung_auch_ohne_einsatz(betrieb):
    betrieb.starte()
    c = betrieb.elw()
    assert c.get("/api/verwaltung/einsaetze").status_code == 200
    elw_passwort.setze(betrieb.data_dir, NEUES)
    for methode, pfad, body in aendernde_aufrufe():
        assert c.request(methode, pfad, json=body).status_code == 401, pfad
    assert status(c)["angemeldet"] is False


def test_neues_passwort_sperrt_die_verwaltung_im_laufenden_einsatz(betrieb):
    c, _ = betrieb.mit_einsatz()
    assert c.get("/api/verwaltung/einsaetze").status_code == 200
    elw_passwort.setze(betrieb.data_dir, NEUES)
    assert c.get("/api/verwaltung/einsaetze").status_code == 401
    assert c.get("/api/auth/me").status_code == 401
    assert status(c)["angemeldet"] is False


def test_abgelaufene_sitzung_oeffnet_die_verwaltung_nicht(betrieb):
    betrieb.starte()
    c = betrieb.elw()
    assert c.get("/api/verwaltung/einsaetze").status_code == 200
    eintraege = sitzungen(betrieb.data_dir)
    for s in eintraege:
        s["gueltig_bis"] = (utcnow() - timedelta(minutes=1)).isoformat()
    (betrieb.data_dir / "elw-sitzungen.json").write_text(json.dumps(eintraege), encoding="utf-8")
    assert c.get("/api/verwaltung/einsaetze").status_code == 401


@pytest.mark.parametrize("weg", ["/api/verwaltung/abmelden", "/api/auth/logout"])
def test_abmelden_in_b_gilt_auch_nach_der_rueckkehr_zu_a(betrieb, weg):
    c, a = betrieb.mit_einsatz("Brand A")
    platz = betrieb.elw("Platz Zwei")
    hash_platz = token_hash(platz)
    cookie = betrieb.client(platz)  # merkt das Cookie, auch wenn der Server es gleich löscht
    c, b = betrieb.wechsle_zu_neuem(c, "Brand B")
    platz = betrieb.client(cookie)
    assert platz.get("/api/auth/me").json()["einsatz"] == "Brand B"

    r = platz.post(weg)
    assert r.status_code == 204, r.text
    assert r.headers["set-cookie"].startswith(f'{COOKIE}=""')
    assert hash_platz not in [s["token_hash"] for s in sitzungen(betrieb.data_dir)]
    with new_session() as db:
        assert db.query(Anmeldung).filter(Anmeldung.token_hash == hash_platz).one().abgemeldet_at is not None
    assert betrieb.client(cookie).get("/api/verwaltung/einsaetze").status_code == 401

    betrieb.fortsetzen(c, a)
    assert betrieb.client(cookie).get("/api/auth/me").status_code == 401
    assert betrieb.client(cookie).get("/api/verwaltung/einsaetze").status_code == 401


def test_abmelden_ohne_einsatz_beendet_die_sitzung(betrieb):
    betrieb.starte()
    c = betrieb.elw()
    cookie = betrieb.client(c)
    assert c.post("/api/verwaltung/abmelden").status_code == 204
    assert sitzungen(betrieb.data_dir) == []
    assert cookie.get("/api/verwaltung/einsaetze").status_code == 401


# --- 412 und 503 aus der Anmeldung ---


def test_fremder_einsatz_im_header_412_und_keine_nachricht(betrieb):
    c, a = betrieb.mit_einsatz("Brand A")
    uid_a = c.get("/api/auth/me").json()["einsatz_uid"]
    c, _ = betrieb.wechsle_zu_neuem(c, "Brand B")
    uid_b = c.get("/api/auth/me").json()["einsatz_uid"]
    alt = {"X-Meldi-Einsatz": uid_a}
    abgewiesen(c.post("/api/messages", json=NACHRICHT, headers=alt), 412, GEWECHSELT)
    abgewiesen(c.get("/api/messages", headers=alt), 412, GEWECHSELT)
    assert c.get("/api/messages").json() == []
    assert c.get("/api/messages", headers={"X-Meldi-Einsatz": uid_b}).status_code == 200
    assert betrieb.client().get("/api/messages", headers=alt).status_code == 401  # erst die Anmeldung
    # Die Verwaltung gehört zu keinem Einsatz
    assert c.get("/api/verwaltung/einsaetze", headers=alt).status_code == 200
    assert c.post(_fortsetzen_url(a), json={}, headers=alt).status_code == 202


def test_waehrend_des_wartens_auf_den_ordner_503_statt_401(betrieb):
    c, _ = betrieb.mit_einsatz("Brand A")
    melder = betrieb.client()
    assert melder.post("/api/auth/login", json=login_daten("Max", "melder", "EA Brand")).status_code == 200
    betrieb.starte(hinweis="ordner_fehlt")
    for client in (betrieb.client(melder), betrieb.client(c), betrieb.client()):
        abgewiesen(client.get("/api/auth/me"), 503, WARTET)
        abgewiesen(client.get("/api/messages"), 503, WARTET)
    elw = betrieb.client(c)
    assert liste(elw)["hinweis"] == "ordner_fehlt" and liste(elw)["aktiv"] is None
    assert status(elw)["angemeldet"] is True and status(elw)["einsatz_laeuft"] is False
    betrieb.starte()  # der Ordner ist wieder da
    assert betrieb.client(melder).get("/api/auth/me").status_code == 200


def test_nach_gescheitertem_start_nennt_die_liste_den_grund(betrieb):
    c, _ = betrieb.mit_einsatz("Brand A")
    betrieb.starte(hinweis="start_fehlgeschlagen")
    elw = betrieb.client(c)
    assert liste(elw)["hinweis"] == "start_fehlgeschlagen" and liste(elw)["aktiv"] is None
    assert elw.get("/api/auth/me").status_code == 401  # kein Warten, also kein 503


# --- Kein Klartext ---


def test_weder_passwort_noch_token_im_klartext_auf_platte_oder_im_log(betrieb, caplog):
    betrieb.starte()
    caplog.set_level(logging.DEBUG)
    c = betrieb.client()
    assert verwaltung_anmelden(c, FALSCH).status_code == 403
    assert verwaltung_anmelden(c, name="Erika Protokoll", funktion="S-Verwaltung").status_code == 200
    token = c.cookies.get(COOKIE)
    assert [set(s) for s in sitzungen(betrieb.data_dir)] == [{"token_hash", "name", "funktion", "stand", "gueltig_bis"}]
    assert sitzungen(betrieb.data_dir)[0]["token_hash"] == token_hash(c)
    log_der_anmeldung = caplog.text
    caplog.clear()
    anlegen(c, "Geheimname")
    warnungen = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert any("Erika Protokoll" in w and "S-Verwaltung" in w for w in warnungen), warnungen
    assert not any("Geheimname" in w for w in warnungen), warnungen
    betrieb.neu_als(c)

    spuren = [token, "Geheim 2026", "Vertraulich"]
    dateien = [p for p in betrieb.data_dir.rglob("*") if p.is_file()]
    assert {"elw-sitzungen.json", "server.json"} <= {p.name for p in dateien}
    for datei in dateien:
        inhalt = datei.read_bytes()
        assert not [s for s in spuren if s.encode() in inhalt], datei.name
    assert not [s for s in spuren if s in log_der_anmeldung + caplog.text]
