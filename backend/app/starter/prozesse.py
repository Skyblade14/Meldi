"""Der Server als Kindprozess, ohne Oberfläche."""

import json
import logging
import os
import secrets
import subprocess
import sys
import threading
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from urllib.parse import urljoin, urlsplit

from app.config import BACKEND_DIR
from app.starter import job, modelle
from app.starter import proxy as proxy_modul
from app.starter.job import Job
from app.starter.ordner import Startauftrag
from app.starter.proxy import EigenerProxy

log = logging.getLogger("meldi.starter")

WINDOWS = sys.platform == "win32"
HEALTH_URL = "http://127.0.0.1:8000/api/health"
ZUGANG_URL = "http://127.0.0.1:8000/api/zugang/starter"
LOKALE_ADRESSE = "http://localhost:8000/"
STARTER_TOKEN = "MELDI_STARTER_TOKEN"
# Eine Windows-Proxy-Einstellung darf die Abfrage von localhost nicht umleiten.
_OHNE_PROXY = urllib.request.build_opener(urllib.request.ProxyHandler({}))


if WINDOWS:
    import msvcrt
else:
    import fcntl

_ES_CONTINUOUS = 0x80000000
_ES_SYSTEM_REQUIRED = 0x00000001


def standby_verhindern() -> None:
    """Muss aus dem Tk-Hauptthread kommen: Der Zustand gilt pro Thread und endet mit ihm."""
    if WINDOWS:
        job.kernel32.SetThreadExecutionState(_ES_CONTINUOUS | _ES_SYSTEM_REQUIRED)


def standby_erlauben() -> None:
    if WINDOWS:
        job.kernel32.SetThreadExecutionState(_ES_CONTINUOUS)


class StarterSperre:
    """Nur ein Startfenster je Rechner. Die Sperre gehört dem Betriebssystem und endet auch bei einem Absturz."""

    def __init__(self, data_dir: Path) -> None:
        self._pfad = data_dir / "starter.lock"
        self._datei = None

    def erwerben(self) -> bool:
        self._pfad.parent.mkdir(parents=True, exist_ok=True)
        datei = self._pfad.open("a+b")
        try:
            if WINDOWS:
                datei.seek(0)
                msvcrt.locking(datei.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                fcntl.flock(datei.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            datei.close()
            return False
        self._datei = datei
        return True

    def freigeben(self) -> None:
        if self._datei is not None:
            self._datei.close()  # gibt die Sperre auf beiden Plattformen frei
            self._datei = None


@dataclass(frozen=True)
class Befehl:
    name: str
    kommando: list[str]
    umgebung: dict[str, str]
    cwd: Path


class Kind:
    def __init__(self, befehl: Befehl, log_dir: Path) -> None:
        self.befehl = befehl
        self.logdatei = log_dir / f"{befehl.name}.log"
        self._prozess: subprocess.Popen | None = None
        self._job: Job | None = None

    @property
    def laeuft(self) -> bool:
        return self._prozess is not None and self._prozess.poll() is None

    @property
    def exitcode(self) -> int | None:
        return self._prozess.poll() if self._prozess is not None else None

    def starte(self) -> None:
        self._schliesse_job()
        self.logdatei.parent.mkdir(parents=True, exist_ok=True)
        with self.logdatei.open("ab") as ausgabe:
            ausgabe.write(f"\n--- Start {datetime.now():%Y-%m-%d %H:%M:%S} ---\n".encode())
            ausgabe.flush()
            self._prozess = subprocess.Popen(
                self.befehl.kommando,
                cwd=self.befehl.cwd,
                env=self.befehl.umgebung,
                stdin=subprocess.DEVNULL,
                stdout=ausgabe,
                stderr=subprocess.STDOUT,
                creationflags=subprocess.CREATE_NO_WINDOW if WINDOWS else 0,
            )
        if WINDOWS:
            try:
                self._job = Job(self._prozess)
            except OSError:
                log.exception("Job-Objekt für %s nicht angelegt", self.befehl.name)

    def stoppe(self, frist: float = 10) -> None:
        if self._prozess is None:
            return
        if self._prozess.poll() is None:
            if self._job is not None:
                self._job.beende()
            else:
                self._prozess.terminate()
            try:
                self._prozess.wait(frist)
            except subprocess.TimeoutExpired:
                self._prozess.kill()
                self._prozess.wait(frist)
        self._schliesse_job()

    def _schliesse_job(self) -> None:
        if self._job is not None:
            self._job.schliesse()
            self._job = None


class Dienste:
    def __init__(self, server: Befehl, log_dir: Path, token: str = "", proxy: EigenerProxy | None = None) -> None:
        self.server = Kind(server, log_dir)
        self.token = token  # holt beim Server die Links mit den Zugangscodes ab
        self.proxy = proxy or EigenerProxy()
        self._sperre = threading.Lock()  # nicht gleichzeitig neu starten und stoppen
        self._beendet = False

    @property
    def adresse(self) -> str:
        if self.proxy.adresse:
            return f"{self.proxy.adresse}/"
        return self.proxy.lokale_adresse

    @property
    def abgestuerzt(self) -> bool:
        return not self.server.laeuft

    def starten(self) -> None:
        self.server.starte()

    def neu_starten(self) -> None:
        with self._sperre:
            if self._beendet:
                return
            if not self.server.laeuft:
                self.server.starte()

    def stoppen(self, frist: float = 10) -> None:
        with self._sperre:
            self._beendet = True
            self.server.stoppe(frist)


def python_fuer_kindprozess() -> str:
    """Das Startfenster läuft unter pythonw.exe. Dessen fehlende Standardausgabe taugt nicht für den Server."""
    pfad = Path(sys.executable)
    return str(pfad.with_name("python.exe")) if pfad.name.lower() == "pythonw.exe" else str(pfad)


def server_umgebung(
    data_dir: Path,
    auftrag: Startauftrag,
    basis: dict[str, str] | None = None,
    *,
    token: str = "",
    adresse: str | None = LOKALE_ADRESSE,
) -> dict[str, str]:
    umgebung = dict(os.environ if basis is None else basis)
    umgebung.update({
        STARTER_TOKEN: token,
        "MELDI_ADRESSE": (adresse or "").rstrip("/"),  # Basis der Links in den QR-Codes
        "MELDI_EINSATZ_KENNUNG": auftrag.kennung,
        "MELDI_EINSATZ_BEZEICHNUNG": auftrag.bezeichnung,
        "MELDI_ABLAGE_DIR": str(auftrag.ordner),
        "MELDI_STT_MODEL_DIR": str(data_dir / "models"),
        "MELDI_STT_MODELL": modelle.lade_wahl(data_dir),
        "MELDI_STT_LOCAL_FILES_ONLY": "true",
        "HF_HUB_OFFLINE": "1",
        "HF_HUB_DISABLE_TELEMETRY": "1",
        # Das Log soll auch kurz vor einem Absturz vollständig und unabhängig von der Windows-Codepage sein.
        "PYTHONUNBUFFERED": "1",
        "PYTHONIOENCODING": "utf-8",
    })
    for geerbt in ("MELDI_ABLAGE_NEU_AUFBAUEN", "MELDI_VERWALTUNG", "MELDI_VERWALTUNG_HINWEIS"):
        umgebung.pop(geerbt, None)
    # None: keine öffentliche Adresse. Der Server liefert dann keine Links und QR-Codes aus (`api/zugang.py`).
    umgebung.pop("MELDI_ADRESSE_FEHLT", None)
    if adresse is None:
        umgebung["MELDI_ADRESSE_FEHLT"] = "true"
    if auftrag.neu_aufbauen:
        umgebung["MELDI_ABLAGE_NEU_AUFBAUEN"] = "true"
    return umgebung


def server_kommando(proxy: EigenerProxy | None = None) -> list[str]:
    """Lauschadresse und Port aus den Einstellungen, ohne sie `127.0.0.1:8000`.

    `--forwarded-allow-ips` steht ausdrücklich da: Nur diesen Absendern glaubt uvicorn `X-Forwarded-Proto` und
    `X-Forwarded-For`, sonst könnte jeder im Netz die Links auf `https://` umbiegen oder seine Adresse fälschen.
    """
    proxy = proxy or EigenerProxy()
    return [
        python_fuer_kindprozess(), "-m", "uvicorn", "--factory", "app.main:create_app", *_netz_argumente(proxy),
    ]


def serverlauf_kommando(proxy: EigenerProxy) -> list[str]:
    """Der Server für `meldi server` (`app/serverlauf.py`), sonst wie `server_kommando`."""
    return [python_fuer_kindprozess(), "-m", "app.serverlauf", *_netz_argumente(proxy)]


def _netz_argumente(proxy: EigenerProxy) -> list[str]:
    return [
        "--host", proxy.lauschadresse, "--port", str(proxy.port),
        "--forwarded-allow-ips", ",".join(proxy.proxy_adressen),
    ]


def server_url(proxy: EigenerProxy | None = None) -> str:
    """Wo das Startfenster den Server abfragt, ohne Schrägstrich am Ende."""
    return HEALTH_URL.removesuffix("/api/health") if proxy is None else proxy.server_url


def lokale_adresse(proxy: EigenerProxy | None = None) -> str:
    return LOKALE_ADRESSE if proxy is None else proxy.lokale_adresse


def oeffnen_ziel(elw_link: str | None, basis: str = LOKALE_ADRESSE) -> str:
    """Wohin „Im Browser öffnen“ geht: über `basis`, meist localhost.

    `localhost` gilt im Browser als sicherer Kontext, der ELW-Rechner braucht so kein HTTPS. Pfad und Code kommen
    aus dem ELW-Link, bis dahin die Startseite.
    """
    if elw_link is None:
        return basis
    link = urlsplit(elw_link)
    ziel = urljoin(basis, link.path)
    return f"{ziel}#{link.fragment}" if link.fragment else ziel


def eigener_proxy(data_dir: Path) -> EigenerProxy:
    """Die Einstellungen aus `einstellungen.json`. Wirft `ProxyFehler` bei einem unbrauchbaren Wert.

    Das Startfenster ruft das vor allem anderen auf, damit ein Fehler vor dem Anlegen des Einsatzes erscheint.
    """
    return proxy_modul.lade(data_dir)


def dienste_fuer(data_dir: Path, auftrag: Startauftrag) -> Dienste:
    """Liest die Einstellungen (`ProxyFehler` bei einem unbrauchbaren Wert, der Start bricht mit der Meldung ab) und
    baut den Server."""
    log_dir = data_dir / "logs"
    proxy = eigener_proxy(data_dir)
    # Je Start neu und nur für den Server, nie in os.environ: Andere Kindprozesse sollen es nicht sehen.
    token = secrets.token_urlsafe(32)
    # Fehlt die Adresse, gibt es keine QR-Codes: Ihre Links zeigten auf diesen Rechner, nicht auf den der Handys.
    umgebung = server_umgebung(data_dir, auftrag, token=token, adresse=proxy.adresse or None)
    server = Befehl("server", server_kommando(proxy), umgebung, BACKEND_DIR)
    return Dienste(server, log_dir, token, proxy)


def _hole_json(anfrage: str | urllib.request.Request, timeout: float) -> dict | None:
    try:
        with _OHNE_PROXY.open(anfrage, timeout=timeout) as antwort:
            daten = json.loads(antwort.read())
    except (OSError, ValueError):  # URLError ist ein OSError
        return None
    return daten if isinstance(daten, dict) else None


def health(url: str = HEALTH_URL, timeout: float = 1.5) -> dict | None:
    """Antwort des Servers oder None, solange er nicht erreichbar ist."""
    return _hole_json(url, timeout)


def zugang(token: str, url: str = ZUGANG_URL, timeout: float = 1.5) -> dict[str, str] | None:
    """ELW-Link mit dem Zugangscode, direkt beim Server und ohne Proxy wie `health`."""
    daten = _hole_json(urllib.request.Request(url, headers={"X-Meldi-Starter": token}), timeout)
    if daten is None or not isinstance(daten.get("elw"), str):
        return None
    return {"elw": daten["elw"]}
