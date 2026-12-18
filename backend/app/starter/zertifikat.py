"""Zertifikat für den WLAN-Namen über deSEC und lego, ohne Oberfläche.

lego spricht mit Let's Encrypt und deSEC (DNS-01, kein offener Port). Das ist die dokumentierte Ausnahme
„Zertifikatserneuerung“ ohne Einsatzdaten. Der deSEC-Token steht nur in `zertifikat.json` im Datenordner und in der
Umgebung des lego-Prozesses, nie auf der Kommandozeile, im Log oder bei Server und Caddy.
"""

import json
import logging
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from pathlib import Path

from cryptography import x509

from app.config import PROJECT_DIR
from app.starter.job import Job

log = logging.getLogger("meldi.starter")

WINDOWS = sys.platform == "win32"
EINSTELLUNGEN_DATEI = "zertifikat.json"
TOKEN_VARIABLE = "DESEC_TOKEN"
# Wie prozesse.STARTER_TOKEN. Hier ausgeschrieben, weil prozesse dieses Modul importiert.
_STARTER_TOKEN = "MELDI_STARTER_TOKEN"
# Ohne Internet hängt lego lange in Wiederholungen. Vor dem Start wartet jemand am Fenster (und kann abbrechen),
# nach dem Start im Hintergrund niemand.
ZEITGRENZE_START = 180
ZEITGRENZE_HINTERGRUND = 600
# So lange wartet lego, bis deSEC den TXT-Eintrag ausliefert. Klar unter jeder Zeitgrenze, damit lego selbst mit
# einer Meldung aufgibt, statt abgeschossen zu werden.
PROPAGATION_TIMEOUT = 90
DNS_ZEITGRENZE = 3  # offline kann die Namensauflösung unter Windows Sekunden hängen
# Let's Encrypt verkürzt die Laufzeit bis 2028 schrittweise auf 45 Tage. Der ELW-Rechner läuft unregelmäßig, deshalb
# früh erneuern. Dieselbe Zahl entscheidet, ob lego überhaupt starten muss.
ERNEUERN_TAGE = 30
WARNEN_TAGE = 14
# Im laufenden Einsatz kostet ein Neustart von Caddy die Handys kurz die Verbindung. Deshalb dort nur kurz vor dem
# Ablauf erneuern, höchstens einmal je VERSUCH_ABSTAND.
NOTFALL_TAGE = 7
VERSUCH_ABSTAND = timedelta(days=1)
_WARTE_TAKT = 0.2  # so schnell greifen Abbruch und Zeitgrenze
# deSEC löscht Namen nach sechs Monaten ohne Änderung, nach einer Warnmail mit vier Wochen Frist. Jede Erneuerung
# ändert den `_acme-challenge`-Eintrag und hält den Namen am Leben.
DESEC_HINWEIS_TAGE = 120

_LABEL = r"(?!-)[a-z0-9-]{1,63}(?<!-)"
_DNS_NAME = re.compile(rf"{_LABEL}(?:\.{_LABEL})+")
_EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
_SERVER = re.compile(r"[a-z0-9-]+|https://\S+")  # Kurzname wie `letsencrypt-staging` oder URL

Resolver = Callable[[str], tuple[str, list[str], list[str]]]


class EinstellungsFehler(ValueError):
    """`zertifikat.json` ist unbrauchbar. Die Meldung nennt nie den Token."""


@dataclass(frozen=True)
class Einstellungen:
    namen: tuple[str, ...]  # der erste ist der WLAN-Name
    desec_token: str = field(repr=False)
    email: str | None = None
    server: str | None = None

    @property
    def host(self) -> str:
        return self.namen[0]

    @property
    def staging(self) -> bool:
        return self.server is not None and "staging" in self.server.lower()


@dataclass(frozen=True)
class Zertifikatsdaten:
    gueltig_ab: datetime
    gueltig_bis: datetime
    namen: frozenset[str]
    staging: bool = False  # Test-Zertifikat, dem kein Handy vertraut


@dataclass(frozen=True)
class Ergebnis:
    erfolgreich: bool
    meldung: str


@dataclass(frozen=True)
class Lage:
    brauchbar: bool  # Caddy kann damit ausliefern
    erneuern: bool  # lego soll laufen
    ursache: str | None = None  # warum nicht brauchbar bzw. warum erneuern


class Stufe(StrEnum):
    WARNUNG = "warnung"
    FEHLER = "fehler"


@dataclass(frozen=True)
class Meldung:
    stufe: Stufe
    text: str


@dataclass(frozen=True)
class Anzeige:
    zeile: str
    meldungen: tuple[Meldung, ...] = ()


def _jetzt() -> datetime:
    return datetime.now(UTC)


def _text(daten: dict, schluessel: str) -> str | None:
    wert = daten.get(schluessel)
    if wert is None:
        return None
    if not isinstance(wert, str):
        raise EinstellungsFehler(f"»{schluessel}« muss ein Text sein")
    return wert.strip() or None


def lade_einstellungen(data_dir: Path) -> Einstellungen | None:
    """None, wenn es keine `zertifikat.json` gibt. Dann bleibt alles bei der lokalen Zertifizierungsstelle."""
    pfad = data_dir / EINSTELLUNGEN_DATEI
    try:
        roh = pfad.read_bytes()
    except FileNotFoundError:
        return None
    except OSError as exc:
        grund = exc.strerror or type(exc).__name__
        raise EinstellungsFehler(f"{EINSTELLUNGEN_DATEI} ist nicht lesbar ({grund})") from None
    try:
        daten = json.loads(roh.decode("utf-8-sig"))  # der Windows-Editor schreibt gern ein BOM
    except UnicodeDecodeError:
        raise EinstellungsFehler(f"{EINSTELLUNGEN_DATEI} ist nicht in UTF-8 gespeichert") from None
    except json.JSONDecodeError as exc:
        # Nur die Stelle, nie den Inhalt: Dort könnte der Token stehen.
        raise EinstellungsFehler(f"{EINSTELLUNGEN_DATEI} ist kein gültiges JSON (Zeile {exc.lineno})") from None
    if not isinstance(daten, dict):
        raise EinstellungsFehler(f"{EINSTELLUNGEN_DATEI} muss ein Objekt mit »namen« und »desec_token« sein")

    namen = daten.get("namen")
    if not isinstance(namen, list) or not namen:
        raise EinstellungsFehler("»namen« muss eine Liste mit mindestens einem Namen sein")
    bereinigt = []
    for nr, name in enumerate(namen, start=1):
        if not isinstance(name, str):
            raise EinstellungsFehler(f"Eintrag {nr} in »namen« ist kein Text")
        name = name.strip().lower()
        # Den Wert selbst nicht nennen, falls dort aus Versehen der Token steht.
        if len(name) > 253 or not _DNS_NAME.fullmatch(name) or name.rsplit(".", 1)[1].isdigit():
            raise EinstellungsFehler(f"Eintrag {nr} in »namen« ist kein gültiger DNS-Name")
        bereinigt.append(name)

    token = _text(daten, "desec_token")
    if token is None:
        raise EinstellungsFehler("»desec_token« fehlt")
    email = _text(daten, "email")
    if email is not None and not _EMAIL.fullmatch(email):
        raise EinstellungsFehler("»email« ist keine gültige Adresse")
    server = _text(daten, "server")
    if server is not None and not _SERVER.fullmatch(server):
        raise EinstellungsFehler("»server« muss ein Kurzname wie letsencrypt-staging oder eine https-Adresse sein")
    return Einstellungen(tuple(dict.fromkeys(bereinigt)), token, email, server)


def zertifikat_pfade(data_dir: Path) -> tuple[Path, Path]:
    """Fest über `--cert.name meldi`, unabhängig von den Namen. Die .crt enthält auch das Zwischenzertifikat."""
    ordner = data_dir / "zertifikat" / "certificates"
    return ordner / "meldi.crt", ordner / "meldi.key"


def lego_programm() -> list[str] | None:
    gebuendelt = PROJECT_DIR / "deploy" / "bin" / "lego.exe"
    gefunden = str(gebuendelt) if gebuendelt.is_file() else shutil.which("lego")
    return [gefunden] if gefunden else None




def lego_kommando(
    einstellungen: Einstellungen, data_dir: Path, programm: list[str], *, erzwingen: bool = False
) -> list[str]:
    kommando = [
        *programm, "--log.format", "text", "run", "--accept-tos",
        "--path", str(data_dir / "zertifikat"), "--dns", "desec", "--cert.name", "meldi",
    ]
    for name in einstellungen.namen:
        kommando += ["--domains", name]
    if einstellungen.email:
        kommando += ["--email", einstellungen.email]
    if einstellungen.server:
        kommando += ["--server", einstellungen.server]
    # --force-cert-domains: Ändert sich die Namensliste, stellt lego neu aus. --no-random-sleep: Ohne Terminal
    # schliefe lego vor einer Erneuerung sonst zufällig lange. ARI bleibt an, das darf früher erneuern.
    kommando += ["--force-cert-domains", "--no-random-sleep", "--renew-days", str(ERNEUERN_TAGE)]
    # Ein vorhandenes, aber unbrauchbares Zertifikat (Schlüssel fehlt, Staging, falscher Name) hielte lego sonst
    # womöglich für noch gültig.
    return kommando + ["--renew-force"] if erzwingen else kommando


def lego_umgebung(einstellungen: Einstellungen, basis: dict[str, str] | None = None) -> dict[str, str]:
    umgebung = {k: v for k, v in (os.environ if basis is None else basis).items() if k != _STARTER_TOKEN}
    umgebung[TOKEN_VARIABLE] = einstellungen.desec_token
    umgebung["DESEC_PROPAGATION_TIMEOUT"] = str(PROPAGATION_TIMEOUT)
    return umgebung


def lies_zertifikat(pfad: Path) -> Zertifikatsdaten | None:
    try:
        # Das eigene Zertifikat steht vor dem Zwischenzertifikat.
        zertifikat = x509.load_pem_x509_certificates(pfad.read_bytes())[0]
    except (OSError, ValueError, IndexError):
        return None
    try:
        san = zertifikat.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        namen = frozenset(n.lower() for n in san.get_values_for_type(x509.DNSName))
    except x509.ExtensionNotFound:
        namen = frozenset()
    # Let's Encrypt schreibt „(STAGING)“ in den Namen der Test-Aussteller.
    staging = "STAGING" in zertifikat.issuer.rfc4514_string().upper()
    return Zertifikatsdaten(zertifikat.not_valid_before_utc, zertifikat.not_valid_after_utc, namen, staging)


def gueltig_bis(pfad: Path) -> datetime | None:
    daten = lies_zertifikat(pfad)
    return daten.gueltig_bis if daten else None


def vorhandenes_zertifikat(data_dir: Path) -> Zertifikatsdaten | None:
    crt, key = zertifikat_pfade(data_dir)
    return lies_zertifikat(crt) if key.is_file() else None


def _datum(zeitpunkt: datetime) -> str:
    return f"{zeitpunkt.astimezone():%d.%m.%Y}"


def lage(einstellungen: Einstellungen, zertifikat: Zertifikatsdaten | None, jetzt: datetime) -> Lage:
    if zertifikat is None:
        return Lage(False, True, "noch keins geholt")
    if zertifikat.gueltig_bis <= jetzt:
        return Lage(False, True, f"abgelaufen am {_datum(zertifikat.gueltig_bis)}")
    if einstellungen.host not in zertifikat.namen:
        return Lage(False, True, f"gilt nicht für {einstellungen.host}")
    if zertifikat.staging and not einstellungen.staging:
        return Lage(False, True, "Test-Zertifikat (Staging), in zertifikat.json steht kein Staging-Server")
    if zertifikat.namen != frozenset(einstellungen.namen):
        return Lage(True, True, "Namen passen nicht zu zertifikat.json")
    if zertifikat.gueltig_bis - jetzt <= timedelta(days=ERNEUERN_TAGE):
        return Lage(True, True, f"läuft am {_datum(zertifikat.gueltig_bis)} ab")
    return Lage(True, False)


def _grund(exc: OSError) -> str:
    return exc.strerror or type(exc).__name__


def _lauf(
    kommando: list[str], umgebung: dict[str, str], cwd: Path, ausgabe, zeitgrenze: float,
    abbruch: threading.Event | None,
) -> int | str:
    """Exitcode von lego, sonst „abgebrochen“ bzw. „zeitgrenze“. lego läuft danach in keinem Fall weiter."""
    prozess = subprocess.Popen(
        kommando,
        cwd=cwd,
        env=umgebung,
        stdin=subprocess.DEVNULL,
        stdout=ausgabe,
        stderr=subprocess.STDOUT,
        creationflags=subprocess.CREATE_NO_WINDOW if WINDOWS else 0,
    )
    job = None
    if WINDOWS:
        try:
            job = Job(prozess)  # endet auch, wenn das Startfenster abstürzt
        except OSError:
            log.exception("Job-Objekt für lego nicht angelegt")
    try:
        ende = time.monotonic() + zeitgrenze
        while True:
            try:
                return prozess.wait(_WARTE_TAKT)
            except subprocess.TimeoutExpired:
                if abbruch is not None and abbruch.is_set():
                    return "abgebrochen"
                if time.monotonic() >= ende:
                    return "zeitgrenze"
    finally:
        if prozess.poll() is None:
            if job is not None:
                job.beende()
            prozess.kill()
            prozess.wait()
        if job is not None:
            job.schliesse()


def besorgen(
    einstellungen: Einstellungen,
    data_dir: Path,
    log_dir: Path,
    zeitgrenze: float = ZEITGRENZE_START,
    *,
    programm: list[str] | None = None,
    abbruch: threading.Event | None = None,
    erzwingen: bool = False,
) -> Ergebnis:
    """Holt oder erneuert das Zertifikat. Scheitert nie mit einer Ausnahme, damit der Start weitergeht."""
    programm = programm or lego_programm()
    if programm is None:
        return Ergebnis(False, "lego nicht gefunden")
    logdatei = log_dir / "lego.log"
    try:
        (data_dir / "zertifikat").mkdir(parents=True, exist_ok=True)
        log_dir.mkdir(parents=True, exist_ok=True)
        ausgabe = logdatei.open("ab")
    except OSError as exc:
        log.warning("Log für lego nicht anlegbar: %s", exc)
        return Ergebnis(False, f"Log für lego nicht anlegbar ({_grund(exc)})")
    with ausgabe:
        try:
            ausgabe.write(f"\n--- Start {datetime.now():%Y-%m-%d %H:%M:%S} ---\n".encode())
            ausgabe.flush()
        except OSError as exc:
            return Ergebnis(False, f"Log für lego nicht beschreibbar ({_grund(exc)})")
        kommando = lego_kommando(einstellungen, data_dir, programm, erzwingen=erzwingen)
        try:
            ausgang = _lauf(kommando, lego_umgebung(einstellungen), data_dir, ausgabe, zeitgrenze, abbruch)
        except OSError as exc:
            log.warning("lego konnte nicht gestartet werden: %s", exc)
            return Ergebnis(False, f"lego konnte nicht gestartet werden ({_grund(exc)})")
        if isinstance(ausgang, str):
            try:
                ausgabe.write(f"--- {ausgang} ---\n".encode())
            except OSError:
                pass
    if ausgang == "abgebrochen":
        return Ergebnis(False, "abgebrochen")
    if ausgang == "zeitgrenze":
        return Ergebnis(False, f"keine Antwort nach {zeitgrenze:g} s, Internet prüfen")
    if ausgang != 0:
        log.warning("lego endete mit Code %s, Log: %s", ausgang, logdatei)
        return Ergebnis(False, f"lego endete mit Code {ausgang}, Log: {logdatei}")
    return Ergebnis(True, "Zertifikat geholt")


def nach_lego(
    einstellungen: Einstellungen, data_dir: Path, ergebnis: Ergebnis, jetzt: datetime
) -> tuple[Ergebnis, Zertifikatsdaten | None]:
    """Liest das Zertifikat neu. Meldet lego Erfolg, passt es aber noch nicht, ist das ein sichtbarer Fehlschlag."""
    neu = vorhandenes_zertifikat(data_dir)
    if not ergebnis.erfolgreich:
        return ergebnis, neu
    danach = lage(einstellungen, neu, jetzt)
    if not danach.brauchbar:
        return Ergebnis(False, f"lego meldet Erfolg, das Zertifikat ist aber nicht brauchbar ({danach.ursache})"), neu
    if danach.erneuern:
        return Ergebnis(False, f"lego meldet Erfolg, das Zertifikat passt aber noch nicht ({danach.ursache})"), neu
    return ergebnis, neu


def _dns_auswerten(name: str, resolver: Resolver | None) -> bool:
    try:
        adressen = (resolver or socket.gethostbyname_ex)(name)[2]
    except (OSError, UnicodeError):
        return False
    eigene = eigene_adressen(resolver)
    return any(a.startswith("127.") or a in eigene for a in adressen)


def eigene_adressen(resolver: Resolver | None = None) -> set[str]:
    try:
        return set((resolver or socket.gethostbyname_ex)(socket.gethostname())[2])
    except (OSError, UnicodeError):
        return set()


def dns_zeigt_hierher(name: str, resolver: Resolver | None = None, zeitgrenze: float = DNS_ZEITGRENZE) -> bool:
    """Nur der Namensdienst des Systems wie bei `meldi_host()`. 127.x zählt wegen des `hosts`-Eintrags am ELW.

    Eigener Thread mit Zeitgrenze, weil die Auflösung offline hängen kann. Zu langsam zählt wie nicht auflösbar.
    """
    ergebnis: list[bool] = []
    faden = threading.Thread(target=lambda: ergebnis.append(_dns_auswerten(name, resolver)), daemon=True)
    faden.start()
    faden.join(zeitgrenze)
    return bool(ergebnis and ergebnis[0])


@dataclass
class Stand:
    """Was das Startfenster in diesem Lauf über das Zertifikat weiß."""

    data_dir: Path
    log_dir: Path
    einstellungen: Einstellungen | None = None
    fehler: str | None = None  # zertifikat.json unbrauchbar
    zertifikat: Zertifikatsdaten | None = None
    aktiv: bool = False  # Caddy liefert das Datei-Zertifikat aus, fest ab dem Start
    erneuerung: Ergebnis | None = None  # letzter Lauf von lego
    letzter_versuch: datetime | None = None
    erneuert_gerade: bool = False
    dns_ok: bool | None = None
    programm: list[str] | None = None  # lego, None: gebündelt oder aus PATH

    @property
    def host(self) -> str:
        assert self.einstellungen is not None
        return self.einstellungen.host

    @property
    def konfiguriert(self) -> bool:
        return self.einstellungen is not None or self.fehler is not None

    def erneuern_noetig(self, jetzt: datetime | None = None) -> bool:
        """Kostet nichts und darf im Takt des Fensters laufen.

        Einmal nach dem Start, wenn das Zertifikat ins Erneuerungsfenster fällt. Danach nur noch kurz vor dem Ablauf
        und höchstens einmal je VERSUCH_ABSTAND.
        """
        if not self.aktiv or self.einstellungen is None or self.erneuert_gerade:
            return False
        jetzt = jetzt or _jetzt()
        if self.letzter_versuch is None:
            return lage(self.einstellungen, self.zertifikat, jetzt).erneuern
        if jetzt - self.letzter_versuch < VERSUCH_ABSTAND:
            return False
        return self.zertifikat is None or self.zertifikat.gueltig_bis - jetzt <= timedelta(days=NOTFALL_TAGE)

    def erneuere(
        self,
        abbruch: threading.Event | None = None,
        jetzt: datetime | None = None,
        zeitgrenze: float = ZEITGRENZE_HINTERGRUND,
    ) -> bool:
        """Läuft im Hintergrund im Betrieb. True, wenn Caddy ein neues, brauchbares Zertifikat laden soll."""
        assert self.einstellungen is not None
        jetzt = jetzt or _jetzt()
        self.erneuert_gerade = True
        self.letzter_versuch = jetzt
        try:
            erzwingen = not lage(self.einstellungen, self.zertifikat, jetzt).brauchbar
            ergebnis = besorgen(
                self.einstellungen, self.data_dir, self.log_dir, zeitgrenze,
                programm=self.programm, abbruch=abbruch, erzwingen=erzwingen,
            )
            self.erneuerung, neu = nach_lego(self.einstellungen, self.data_dir, ergebnis, jetzt)
            # Auch ein noch nicht ganz passendes, aber brauchbares neues Zertifikat ist besser als das alte.
            if neu is None or neu == self.zertifikat or not lage(self.einstellungen, neu, jetzt).brauchbar:
                return False
            self.zertifikat = neu
            return True
        finally:
            self.erneuert_gerade = False

    def anzeige(self, jetzt: datetime | None = None) -> Anzeige:
        """Neu bewertet bei jedem Aufruf: Läuft das Zertifikat im Einsatz ab, wird die Anzeige rot."""
        jetzt = jetzt or _jetzt()
        if self.fehler is not None:
            return Anzeige("lokale Zertifizierungsstelle", (Meldung(
                Stufe.FEHLER,
                f"{EINSTELLUNGEN_DATEI} fehlerhaft: {self.fehler}. Handys ohne installiertes Zertifikat kommen nicht "
                "hinein.",
            ),))
        if self.einstellungen is None:
            return Anzeige("lokale Zertifizierungsstelle")

        meldungen = []
        fehlgeschlagen = self.erneuerung is not None and not self.erneuerung.erfolgreich
        if self.aktiv and self.zertifikat is not None:
            bis = _datum(self.zertifikat.gueltig_bis)
            rest = self.zertifikat.gueltig_bis - jetzt
            if rest <= timedelta(0):
                zeile = f"abgelaufen am {bis}"
                meldungen.append(Meldung(
                    Stufe.FEHLER, "Zertifikat abgelaufen: Die Handys zeigen eine Zertifikatswarnung. Internet prüfen."
                ))
            else:
                zeile = f"gültig bis {bis}"
                if rest < timedelta(days=WARNEN_TAGE):
                    text = f"Zertifikat läuft am {bis} ab."
                    if fehlgeschlagen:
                        text = "Erneuerung fehlgeschlagen, Internet prüfen."
                    meldungen.append(Meldung(Stufe.WARNUNG, text))
            if self.erneuert_gerade:
                zeile += ", wird erneuert..."
            elif fehlgeschlagen:
                zeile += f", Erneuerung fehlgeschlagen: {self.erneuerung.meldung}"
            if self.zertifikat.staging:
                meldungen.append(Meldung(Stufe.WARNUNG, "Test-Zertifikat (Staging): Handys vertrauen ihm nicht."))
            if self.dns_ok is False:
                meldungen.append(Meldung(
                    Stufe.WARNUNG, f"DNS-Eintrag zeigt nicht auf diesen Rechner ({self.einstellungen.host})."
                ))
        else:
            ursache = self.erneuerung.meldung if fehlgeschlagen else None
            ursache = ursache or lage(self.einstellungen, self.zertifikat, jetzt).ursache
            zeile = "keins, lokale Zertifizierungsstelle"
            meldungen.append(Meldung(
                Stufe.FEHLER,
                "Kein Zertifikat: Handys ohne installiertes Zertifikat kommen nicht hinein"
                + (f" ({ursache})." if ursache else "."),
            ))
        if self.zertifikat is not None and jetzt - self.zertifikat.gueltig_ab > timedelta(days=DESEC_HINWEIS_TAGE):
            meldungen.append(Meldung(
                Stufe.WARNUNG,
                "Das Zertifikat wurde seit über vier Monaten nicht erneuert. deSEC löscht den Namen nach sechs "
                "Monaten ohne Änderung: mit Internet starten oder auf die Warnmail von deSEC reagieren.",
            ))
        return Anzeige(zeile, tuple(meldungen))


def beim_start(
    data_dir: Path,
    log_dir: Path,
    *,
    melde: Callable[[str], None] | None = None,
    programm: list[str] | None = None,
    abbruch: threading.Event | None = None,
    resolver: Resolver | None = None,
    jetzt: datetime | None = None,
    zeitgrenze: float = ZEITGRENZE_START,
    dns_zeitgrenze: float = DNS_ZEITGRENZE,
) -> Stand:
    """Entscheidet vor dem Start von Caddy. lego läuft hier nur, wenn es kein brauchbares Zertifikat gibt.

    Ein gesetztes `abbruch` beendet lego sofort, gestartet wird dann mit der lokalen Zertifizierungsstelle.
    """
    jetzt = jetzt or _jetzt()
    stand = Stand(data_dir, log_dir, programm=programm)
    try:
        stand.einstellungen = lade_einstellungen(data_dir)
    except EinstellungsFehler as exc:
        log.warning("%s fehlerhaft: %s", EINSTELLUNGEN_DATEI, exc)
        stand.fehler = str(exc)
        return stand
    if stand.einstellungen is None:
        return stand

    stand.zertifikat = vorhandenes_zertifikat(data_dir)
    if not lage(stand.einstellungen, stand.zertifikat, jetzt).brauchbar:
        if melde is not None:
            melde("Zertifikat wird geholt...")
        stand.letzter_versuch = jetzt
        ergebnis = besorgen(
            stand.einstellungen, data_dir, log_dir, zeitgrenze, programm=programm, abbruch=abbruch,
            erzwingen=zertifikat_pfade(data_dir)[0].exists(),
        )
        stand.erneuerung, stand.zertifikat = nach_lego(stand.einstellungen, data_dir, ergebnis, jetzt)
    stand.aktiv = lage(stand.einstellungen, stand.zertifikat, jetzt).brauchbar
    if stand.aktiv:
        stand.dns_ok = dns_zeigt_hierher(stand.einstellungen.host, resolver, dns_zeitgrenze)
    return stand
