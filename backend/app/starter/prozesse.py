"""Server und Caddy als Kindprozesse, ohne Oberfläche."""

import json
import logging
import os
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from urllib.parse import urljoin, urlsplit

from app.config import BACKEND_DIR, PROJECT_DIR
from app.starter import job, modelle, zertifikat
from app.starter import proxy as proxy_modul
from app.starter import verbindung as verb
from app.starter.job import Job
from app.starter.ordner import Startauftrag
from app.starter.proxy import EigenerProxy
from app.starter.verbindung import Verbindung

log = logging.getLogger("meldi.starter")

WINDOWS = sys.platform == "win32"
HEALTH_URL = "http://127.0.0.1:8000/api/health"
ZUGANG_URL = "http://127.0.0.1:8000/api/zugang/starter"
LOKALE_ADRESSE = "http://localhost:8000/"
CA_ROOT_VARIABLE = "MELDI_CA_ROOT"
STARTER_TOKEN = "MELDI_STARTER_TOKEN"
CADDYFILE = PROJECT_DIR / "deploy" / "Caddyfile"
CADDYFILE_ZERTIFIKAT = PROJECT_DIR / "deploy" / "Caddyfile.zertifikat"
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
    def __init__(
        self,
        server: Befehl,
        caddy: Befehl | None,
        log_dir: Path,
        host: str = "localhost",
        token: str = "",
        zertifikat: zertifikat.Stand | None = None,
        verbindung: Verbindung = Verbindung.LOKAL,
        ca_root: Path | None = None,
        proxy: EigenerProxy | None = None,
    ) -> None:
        self.server = Kind(server, log_dir)
        self.caddy = Kind(caddy, log_dir) if caddy is not None else None
        self.host = host
        self.token = token  # holt beim Server die Links mit den Zugangscodes ab
        self.proxy = proxy  # gesetzt, wenn Meldi ohne unseren Vorbau hinter einem eigenen Proxy läuft
        # Mit eigenem Proxy ist ein fehlender Caddy gewollt und kein Fehler.
        self.caddy_fehler: str | None = None if caddy is not None or proxy is not None else "Caddy nicht gefunden"
        self.zertifikat = zertifikat  # None ohne zertifikat.json oder bei Verbindungsart lokal
        self.verbindung = verbindung
        self.ca_root = ca_root  # Root-Zertifikat der lokalen CA, None solange das deSEC-Zertifikat im Betrieb ist
        self._sperre = threading.Lock()
        self._abbruch = threading.Event()  # beendet eine laufende Erneuerung samt lego beim Beenden
        self._erneuerung = threading.Lock()  # gehalten, solange lego im Betrieb läuft
        self._caddy_wechsel = False

    @property
    def caddy_laeuft(self) -> bool:
        """Auch während des Neustarts nach einer Erneuerung, damit er nicht als Absturz erscheint."""
        return self.caddy is not None and (self.caddy.laeuft or self._caddy_wechsel)

    @property
    def adresse(self) -> str:
        # Der Server lauscht nur auf Loopback. Ohne Caddy ist er nur am ELW-Rechner direkt erreichbar.
        if self.caddy_laeuft:
            return f"https://{self.host}/"
        if self.proxy is not None and self.proxy.adresse:
            return f"{self.proxy.adresse}/"
        return LOKALE_ADRESSE if self.proxy is None else self.proxy.lokale_adresse

    @property
    def abgestuerzt(self) -> bool:
        return not self.server.laeuft or (self.caddy is not None and not self.caddy_laeuft)

    def _starte_caddy(self) -> None:
        if self.caddy is None:
            return
        try:
            self.caddy.starte()
            self.caddy_fehler = None
        except OSError as exc:
            # Der Server soll auch ohne Caddy laufen, am ELW-Rechner ist er weiter erreichbar.
            log.exception("Caddy konnte nicht gestartet werden")
            self.caddy_fehler = f"Caddy konnte nicht gestartet werden: {exc}"

    def starten(self) -> None:
        self.server.starte()
        self._starte_caddy()

    def neu_starten(self) -> None:
        with self._sperre:  # nicht gleichzeitig mit caddy_neu_starten oder stoppen
            if self._abbruch.is_set():
                return
            if not self.server.laeuft:
                self.server.starte()
            if self.caddy is not None and not self.caddy.laeuft:
                self._starte_caddy()

    def erneuerung_noetig(self, jetzt: datetime | None = None) -> bool:
        return self.zertifikat is not None and not self._abbruch.is_set() and self.zertifikat.erneuern_noetig(jetzt)

    def zertifikat_erneuern(
        self, jetzt: datetime | None = None, zeitgrenze: float = zertifikat.ZEITGRENZE_HINTERGRUND
    ) -> None:
        """Im Hintergrund während des Betriebs, damit ein Start ohne Internet nicht an lego hängt."""
        if not self._erneuerung.acquire(blocking=False):
            return  # läuft schon
        try:
            if not self.erneuerung_noetig(jetzt):
                return
            assert self.zertifikat is not None
            if self.zertifikat.erneuere(self._abbruch, jetzt, zeitgrenze):
                self.caddy_neu_starten()
        finally:
            self._erneuerung.release()

    def caddy_neu_starten(self) -> None:
        """Caddy liest Datei-Zertifikate nur beim Start, ein laufender Prozess behielte das alte.

        Die Handys verlieren dabei kurz die Verbindung und bauen sie selbst wieder auf. Der Wechsel zählt nicht als
        Absturz, sonst meldete der Takt des Startfensters ihn als solchen.
        """
        with self._sperre:
            if self.caddy is None or self._abbruch.is_set():
                return
            self._caddy_wechsel = True
            try:
                self.caddy.stoppe()
                self._starte_caddy()
            finally:
                self._caddy_wechsel = False

    def stoppen(self, frist: float = 10) -> None:
        # lego prüft das Ereignis alle paar Zehntelsekunden und wird dann beendet. Kurz darauf warten, damit es nie
        # verwaist weiterläuft.
        self._abbruch.set()
        if self._erneuerung.acquire(timeout=frist):
            self._erneuerung.release()
        with self._sperre:  # wartet einen laufenden Neustart von Caddy ab
            # Caddy zuerst, damit während des Herunterfahrens keine neuen Anfragen mehr ankommen.
            if self.caddy is not None:
                self.caddy.stoppe(frist)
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
    ca_root: Path | None = None,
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
    umgebung.pop("MELDI_ABLAGE_NEU_AUFBAUEN", None)
    # None: keine öffentliche Adresse. Der Server liefert dann keine Links und QR-Codes aus (`api/zugang.py`).
    umgebung.pop("MELDI_ADRESSE_FEHLT", None)
    if adresse is None:
        umgebung["MELDI_ADRESSE_FEHLT"] = "true"
    umgebung.pop(zertifikat.TOKEN_VARIABLE, None)
    umgebung.pop(CA_ROOT_VARIABLE, None)  # nie ein Wert von außen: Mit deSEC gibt es kein Root zum Ausliefern
    if ca_root is not None:
        umgebung[CA_ROOT_VARIABLE] = str(ca_root)
    if auftrag.neu_aufbauen:
        umgebung["MELDI_ABLAGE_NEU_AUFBAUEN"] = "true"
    return umgebung


def server_kommando(proxy: EigenerProxy | None = None) -> list[str]:
    """Mit unserem Vorbau immer `127.0.0.1:8000`. Nur mit eigenem Proxy gelten dessen Einstellungen.

    `--forwarded-allow-ips` steht ausdrücklich da: Nur diesen Absendern glaubt uvicorn `X-Forwarded-Proto` und
    `X-Forwarded-For`, sonst könnte jeder im Netz die Links auf `https://` umbiegen oder seine Adresse fälschen.
    """
    proxy = proxy or EigenerProxy()
    return [
        python_fuer_kindprozess(), "-m", "uvicorn", "--factory", "app.main:create_app",
        "--host", proxy.lauschadresse, "--port", str(proxy.port),
        "--forwarded-allow-ips", ",".join(proxy.proxy_adressen),
    ]


CADDY_DATEI = "caddy.exe" if os.name == "nt" else "caddy"  # so nennt tools/caddy_bauen.py den eigenen Build


def caddy_programm() -> str | None:
    """Der eigene Build (tools/caddy_bauen.py) hat Vorrang vor einem Caddy im PATH, der kein deSEC-Modul hat."""
    gebaut = PROJECT_DIR / "deploy" / "bin" / CADDY_DATEI
    return str(gebaut) if gebaut.is_file() else shutil.which("caddy")


def caddy_kommando(datei: Path = CADDYFILE) -> list[str] | None:
    gefunden = caddy_programm()
    if gefunden is None:
        return None
    return [gefunden, "run", "--adapter", "caddyfile", "--config", str(datei)]


def caddy_umgebung(
    host: str, data_dir: Path, stand: zertifikat.Stand | None = None, basis: dict[str, str] | None = None
) -> dict[str, str]:
    geheim = {STARTER_TOKEN, zertifikat.TOKEN_VARIABLE, "MELDI_TLS_CERT", "MELDI_TLS_KEY"}
    umgebung = {k: v for k, v in (os.environ if basis is None else basis).items() if k not in geheim}
    umgebung["MELDI_HOST"] = host
    # Schrägstriche wie bei den Zertifikatspfaden. Caddy legt sonst alles im Benutzerprofil ab.
    umgebung["MELDI_CADDY_DIR"] = verb.caddy_dir(data_dir).as_posix()
    if stand is not None and stand.aktiv:
        crt, key = zertifikat.zertifikat_pfade(stand.data_dir)
        # Schrägstriche: Im Caddyfile würden Backslashes sonst als Escape-Zeichen gelesen.
        umgebung |= {"MELDI_TLS_CERT": crt.as_posix(), "MELDI_TLS_KEY": key.as_posix()}
    return umgebung


def meldi_host(umgebung: dict[str, str] | None = None) -> str:
    """MELDI_HOST oder die erste eigene Adresse. Fragt nur den lokalen Namensdienst, nichts nach außen."""
    gesetzt = (os.environ if umgebung is None else umgebung).get("MELDI_HOST", "").strip()
    if gesetzt:
        return gesetzt
    try:
        adressen = socket.gethostbyname_ex(socket.gethostname())[2]
    except OSError:
        return "localhost"
    for adresse in adressen:
        if not adresse.startswith(("127.", "169.254.")):
            return adresse
    return "localhost"


def adresse_fuer(host: str, mit_caddy: bool) -> str:
    return f"https://{host}/" if mit_caddy else LOKALE_ADRESSE


def server_url(proxy: EigenerProxy | None = None) -> str:
    """Wo das Startfenster den Server abfragt, ohne Schrägstrich am Ende."""
    return HEALTH_URL.removesuffix("/api/health") if proxy is None else proxy.server_url


def lokale_adresse(proxy: EigenerProxy | None = None) -> str:
    return LOKALE_ADRESSE if proxy is None else proxy.lokale_adresse


def oeffnen_ziel(elw_link: str | None, basis: str = LOKALE_ADRESSE) -> str:
    """Wohin „Im Browser öffnen“ geht: über `basis`, meist localhost, auch wenn Caddy läuft.

    `localhost` gilt im Browser als sicherer Kontext, der ELW-Rechner braucht so kein Zertifikat. Pfad und Code kommen
    aus dem ELW-Link, bis dahin die Startseite.
    """
    if elw_link is None:
        return basis
    link = urlsplit(elw_link)
    ziel = urljoin(basis, link.path)
    return f"{ziel}#{link.fragment}" if link.fragment else ziel


def eigener_proxy(data_dir: Path) -> EigenerProxy | None:
    """Die Einstellungen für den Betrieb ohne Vorbau, None mit Caddy. Wirft `ProxyFehler` bei einem unbrauchbaren Wert.

    Das Startfenster ruft das vor allem anderen auf, damit ein Fehler vor dem Anlegen des Einsatzes erscheint.
    """
    return None if caddy_kommando(CADDYFILE) else proxy_modul.lade(data_dir)


def dienste_fuer(
    data_dir: Path,
    auftrag: Startauftrag,
    *,
    melde: Callable[[str], None] | None = None,
    lego: list[str] | None = None,
    abbruch: threading.Event | None = None,
    verbindung: Verbindung | None = None,
) -> Dienste:
    """Kann mit deSEC und ohne brauchbares Zertifikat bis zu `zertifikat.ZEITGRENZE_START` dauern, daher nur im
    Hintergrund.

    `abbruch` beendet ein laufendes lego sofort, dann geht es mit der lokalen Zertifizierungsstelle weiter.
    `verbindung` ist die gewählte Art, ohne Angabe die gespeicherte bzw. die Vorgabe. Bei „lokal“ läuft nie lego.
    """
    log_dir = data_dir / "logs"
    # Ohne Caddy läuft Meldi hinter einem eigenen Proxy: Dann gelten dessen Einstellungen (ProxyFehler bei einem
    # unbrauchbaren Wert, der Start bricht mit der Meldung ab), und es gibt weder lego noch eine lokale CA.
    proxy = eigener_proxy(data_dir)
    art = Verbindung.LOKAL if proxy is not None else verb.wirksam(data_dir, verbindung)
    stand = None  # bei „lokal“ weder lego noch DNS-Prüfung
    if art is Verbindung.DESEC:
        stand = zertifikat.beim_start(data_dir, log_dir, melde=melde, programm=lego, abbruch=abbruch)
    zertifikat_aktiv = stand is not None and stand.aktiv
    if proxy is None:
        verb.uebernimm_alte_ca(data_dir)  # vor dem ersten Start von Caddy, fängt Fehler selbst ab
    # Im Zertifikat-Betrieb immer der erste Name, auch gegen ein gesetztes MELDI_HOST: Das Zertifikat gilt nur für
    # seine Namen, ein anderer Host in den QR-Links endete auf den Handys in einer Zertifikatswarnung.
    if proxy is not None:
        host = (urlsplit(proxy.adresse).hostname if proxy.adresse else None) or meldi_host()
    else:
        host = stand.host if stand is not None and zertifikat_aktiv else meldi_host()
    kommando = None if proxy is not None else caddy_kommando(CADDYFILE_ZERTIFIKAT if zertifikat_aktiv else CADDYFILE)
    # Solange das deSEC-Zertifikat nicht im Betrieb ist, liefert der Server das Root der lokalen CA unter /zertifikat.
    ca_root = None if zertifikat_aktiv or proxy is not None else verb.ca_root(data_dir)
    # Je Start neu und nur für den Server, nie in os.environ: Caddy und andere Kindprozesse sollen es nicht sehen.
    token = secrets.token_urlsafe(32)
    if proxy is not None:
        # Fehlt die Adresse, gibt es keine QR-Codes: Ihre Links zeigten auf diesen Rechner, nicht auf den der Handys.
        adresse = proxy.adresse or None
    else:
        adresse = adresse_fuer(host, kommando is not None)
    umgebung = server_umgebung(data_dir, auftrag, token=token, adresse=adresse, ca_root=ca_root)
    server = Befehl("server", server_kommando(proxy), umgebung, BACKEND_DIR)
    caddy = Befehl("caddy", kommando, caddy_umgebung(host, data_dir, stand), PROJECT_DIR) if kommando else None
    return Dienste(
        server, caddy, log_dir, host, token, stand if stand is not None and stand.konfiguriert else None, art, ca_root,
        proxy,
    )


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
    """Melder- und ELW-Link mit den Zugangscodes, direkt beim Server und ohne Proxy wie `health`."""
    daten = _hole_json(urllib.request.Request(url, headers={"X-Meldi-Starter": token}), timeout)
    if daten is None or not all(isinstance(daten.get(k), str) for k in ("melder", "elw")):
        return None
    return {"melder": daten["melder"], "elw": daten["elw"]}
