"""Zertifikat für den WLAN-Namen über deSEC, geholt und erneuert von Caddy, ohne Oberfläche.

Caddy (eigener Build mit dem Modul caddy-dns/desec) spricht mit Let's Encrypt und deSEC (DNS-01, kein offener Port).
Das ist die dokumentierte Ausnahme „Zertifikatserneuerung“ ohne Einsatzdaten. Der deSEC-Token steht nur in
`zertifikat.json` im Datenordner und in der Umgebung von Caddy, nie auf der Kommandozeile, im Log oder beim Server.
Das Startfenster liest nur, was Caddy in seinem Speicher (`data/caddy/`) ablegt, und entscheidet daraus über Start
und Rückfall auf die lokale Zertifizierungsstelle.
"""

import json
import logging
import re
import socket
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from pathlib import Path
from urllib.parse import urlsplit

from cryptography import x509

log = logging.getLogger("meldi.starter")

EINSTELLUNGEN_DATEI = "zertifikat.json"
TOKEN_VARIABLE = "DESEC_TOKEN"
ACME_PRODUKTION = "https://acme-v02.api.letsencrypt.org/directory"
ACME_STAGING = "https://acme-staging-v02.api.letsencrypt.org/directory"
# So lange wartet das Startfenster nach dem Start von Caddy auf das erste Zertifikat. Ohne Internet käme es nie, vor dem
# Start wartet jemand am Fenster und kann abbrechen. Caddy selbst gibt nach 90 s Wartezeit auf die DNS-Ausbreitung auf
# und versucht es später erneut.
ZEITGRENZE_START = 180
DNS_ZEITGRENZE = 3  # offline kann die Namensauflösung unter Windows Sekunden hängen
# Caddy erneuert ab einem Drittel Restlaufzeit. Bleiben weniger als 14 Tage, klappt die Erneuerung offenbar nicht.
WARNEN_TAGE = 14
_WARTE_TAKT = 0.2  # so schnell greifen Abbruch und Zeitgrenze
# deSEC löscht Namen nach sechs Monaten ohne Änderung, nach einer Warnmail mit vier Wochen Frist. Jede Erneuerung
# ändert den `_acme-challenge`-Eintrag und hält den Namen am Leben.
DESEC_HINWEIS_TAGE = 120

_LABEL = r"(?!-)[a-z0-9-]{1,63}(?<!-)"
_DNS_NAME = re.compile(rf"{_LABEL}(?:\.{_LABEL})+")
# Eng gefasst, weil die Adresse als Text in die Konfiguration von Caddy eingesetzt wird (`MELDI_EMAIL_OPTION`).
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_PFAD = re.compile(r"[A-Za-z0-9._~/-]*")
_IP = re.compile(r"\d{1,3}(?:\.\d{1,3}){3}")
_KURZNAMEN = {"letsencrypt": ACME_PRODUKTION, "letsencrypt-staging": ACME_STAGING}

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

    @property
    def acme_ca(self) -> str:
        """Das ACME-Verzeichnis, das Caddy nimmt: Let's Encrypt, mit Staging dessen Test-Server."""
        if self.server is None:
            return ACME_PRODUKTION
        return _KURZNAMEN.get(self.server, self.server)


@dataclass(frozen=True)
class Zertifikatsdaten:
    gueltig_ab: datetime
    gueltig_bis: datetime
    namen: frozenset[str]
    staging: bool = False  # Test-Zertifikat, dem kein Handy vertraut


@dataclass(frozen=True)
class Lage:
    brauchbar: bool  # Caddy kann damit ausliefern
    ursache: str | None = None  # warum nicht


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


def _acme_adresse_ok(server: str) -> bool:
    """Eine https-Adresse ohne Zeichen, die Caddy in `dir` als Platzhalter deuten würde (`{env.…}`, `{file.…}`): Der
    Wert ginge sonst mit dem Token an einen fremden Host oder läse Dateien. Daher nur Host, Port und einfacher Pfad."""
    try:
        teile = urlsplit(server)
        port = teile.port  # wirft ValueError bei `:abc` oder außerhalb 0-65535
    except ValueError:
        return False
    host = teile.hostname or ""
    if teile.scheme != "https" or teile.query or teile.fragment or "@" in teile.netloc or port == 0:
        return False
    if not (host == "localhost" or _IP.fullmatch(host) or (_DNS_NAME.fullmatch(host) and len(host) <= 253)):
        return False
    return _PFAD.fullmatch(teile.path) is not None and teile.netloc == host + (f":{port}" if port else "")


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
    if server is not None and server not in _KURZNAMEN and not _acme_adresse_ok(server):
        raise EinstellungsFehler("»server« muss letsencrypt, letsencrypt-staging oder eine https-Adresse sein")
    return Einstellungen(tuple(dict.fromkeys(bereinigt)), token, email, server)



def caddy_dir(data_dir: Path) -> Path:
    return data_dir / "caddy"


def _sicher(text: str) -> str:
    """Wie `KeyBuilder.Safe` in certmagic (storage.go): kleingeschrieben, wenige Zeichen ersetzt, der Rest gefiltert."""
    text = text.lower().strip()
    for alt, neu in ((" ", "_"), ("+", "_plus_"), ("*", "wildcard_"), (":", "-"), ("..", "")):
        text = text.replace(alt, neu)
    return re.sub(r"[^A-Za-z0-9_@.-]", "", text)


def ca_verzeichnis(acme_url: str) -> str:
    """Der Ordner unter `certificates/`, in dem Caddy die Zertifikate dieser CA ablegt.

    Nachgebaut nach `ACMEIssuer.issuerKey` (certmagic acmeissuer.go): Host (mit Port) der ACME-URL, dazu der Pfad mit
    `-` statt `/` und ohne führende und folgende Bindestriche, danach `Safe`. Aus der Produktions-URL von Let's Encrypt
    wird `acme-v02.api.letsencrypt.org-directory`. Ein Test hält die beiden bekannten Namen fest.
    """
    teile = urlsplit(acme_url)
    schluessel = teile.hostname or acme_url
    if teile.port:
        schluessel += f":{teile.port}"
    pfad = teile.path.replace("/", "-").replace("\\", "-").strip("-")
    if pfad:
        schluessel += f"-{pfad}"
    return _sicher(schluessel)


def zertifikat_pfad(data_dir: Path, einstellungen: Einstellungen) -> Path:
    """Wo Caddy das Zertifikat für den WLAN-Namen ablegt: `certificates/<ca-verzeichnis>/<name>/<name>.crt`.

    Die Datei enthält auch das Zwischenzertifikat. Mit Staging liegt sie in einem anderen Ordner als mit dem echten
    Server, ein altes Test-Zertifikat stört den echten Betrieb also nicht.
    """
    name = _sicher(einstellungen.host)
    return caddy_dir(data_dir) / "certificates" / ca_verzeichnis(einstellungen.acme_ca) / name / f"{name}.crt"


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


def vorhandenes_zertifikat(data_dir: Path, einstellungen: Einstellungen) -> Zertifikatsdaten | None:
    return lies_zertifikat(zertifikat_pfad(data_dir, einstellungen))


def _datum(zeitpunkt: datetime) -> str:
    return f"{zeitpunkt.astimezone():%d.%m.%Y}"


def lage(einstellungen: Einstellungen, zertifikat: Zertifikatsdaten | None, jetzt: datetime) -> Lage:
    if zertifikat is None:
        return Lage(False, "noch keins geholt")
    if zertifikat.gueltig_bis <= jetzt:
        return Lage(False, f"abgelaufen am {_datum(zertifikat.gueltig_bis)}")
    if einstellungen.host not in zertifikat.namen:
        return Lage(False, f"gilt nicht für {einstellungen.host}")
    if zertifikat.staging and not einstellungen.staging:
        return Lage(False, "Test-Zertifikat (Staging), in zertifikat.json steht kein Staging-Server")
    return Lage(True)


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
    """Was das Startfenster in diesem Lauf über das Zertifikat weiß. Gelesen wird immer aus dem Speicher von Caddy."""

    data_dir: Path
    log_dir: Path
    einstellungen: Einstellungen | None = None
    fehler: str | None = None  # zertifikat.json unbrauchbar
    aktiv: bool = False  # Caddy läuft mit dem deSEC-Caddyfile und bedient damit, nicht die lokale CA
    rueckfall: str | None = None  # warum es auf die lokale CA zurückfiel
    dns_ok: bool | None = None
    _gelesen: tuple[tuple[int, int] | None, Zertifikatsdaten | None] = field(
        default=(None, None), init=False, repr=False, compare=False
    )

    @property
    def host(self) -> str:
        assert self.einstellungen is not None
        return self.einstellungen.host

    @property
    def konfiguriert(self) -> bool:
        return self.einstellungen is not None or self.fehler is not None

    @property
    def caddy_log(self) -> Path:
        return self.log_dir / "caddy.log"

    @property
    def zertifikat(self) -> Zertifikatsdaten | None:
        """Neu aus dem Speicher von Caddy, wenn sich die Datei geändert hat. Das Fenster fragt das im Takt ab."""
        if self.einstellungen is None:
            return None
        pfad = zertifikat_pfad(self.data_dir, self.einstellungen)
        try:
            stat = pfad.stat()
            marke: tuple[int, int] | None = (stat.st_mtime_ns, stat.st_size)
        except OSError:
            marke = None
        if marke is None:
            return None
        if marke != self._gelesen[0]:
            daten = lies_zertifikat(pfad)
            if daten is None:
                return None  # nicht merken: Unter Windows ist die Datei kurz gesperrt, beim nächsten Mal geht es
            self._gelesen = (marke, daten)
        return self._gelesen[1]

    def lage(self, jetzt: datetime | None = None) -> Lage:
        assert self.einstellungen is not None
        return lage(self.einstellungen, self.zertifikat, jetzt or _jetzt())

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

        zertifikat = self.zertifikat
        if not self.aktiv:
            ursache = self.rueckfall or lage(self.einstellungen, zertifikat, jetzt).ursache
            return Anzeige("keins, lokale Zertifizierungsstelle", (Meldung(
                Stufe.FEHLER,
                "Kein Zertifikat: Handys ohne installiertes Zertifikat kommen nicht hinein"
                + (f" ({ursache}, Log: {self.caddy_log})." if ursache else "."),
            ),))
        if zertifikat is None:
            return Anzeige("Zertifikat wird geholt...")

        meldungen = []
        bis = _datum(zertifikat.gueltig_bis)
        rest = zertifikat.gueltig_bis - jetzt
        if rest <= timedelta(0):
            zeile = f"abgelaufen am {bis}"
            meldungen.append(Meldung(
                Stufe.FEHLER, "Zertifikat abgelaufen: Die Handys zeigen eine Zertifikatswarnung. Internet prüfen."
            ))
        else:
            zeile = f"gültig bis {bis}"
            if rest < timedelta(days=WARNEN_TAGE):
                meldungen.append(Meldung(
                    Stufe.WARNUNG,
                    f"Zertifikat läuft am {bis} ab, die Erneuerung hat nicht geklappt. Internet prüfen, "
                    f"Log: {self.caddy_log}.",
                ))
        if zertifikat.staging:
            meldungen.append(Meldung(Stufe.WARNUNG, "Test-Zertifikat (Staging): Handys vertrauen ihm nicht."))
        if self.dns_ok is False:
            meldungen.append(Meldung(
                Stufe.WARNUNG, f"DNS-Eintrag zeigt nicht auf diesen Rechner ({self.einstellungen.host})."
            ))
        if jetzt - zertifikat.gueltig_ab > timedelta(days=DESEC_HINWEIS_TAGE):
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
    resolver: Resolver | None = None,
    jetzt: datetime | None = None,
    dns_zeitgrenze: float = DNS_ZEITGRENZE,
) -> Stand:
    """Liest `zertifikat.json` und den Speicher von Caddy. Wartet nie: Das Holen ist Sache von Caddy.

    `aktiv` heißt hier nur „brauchbar vorhanden“. Fehlt es, wartet `warte_auf_zertifikat` nach dem Start von Caddy.
    """
    jetzt = jetzt or _jetzt()
    stand = Stand(data_dir, log_dir)
    try:
        stand.einstellungen = lade_einstellungen(data_dir)
    except EinstellungsFehler as exc:
        log.warning("%s fehlerhaft: %s", EINSTELLUNGEN_DATEI, exc)
        stand.fehler = str(exc)
        return stand
    if stand.einstellungen is None:
        return stand
    if stand.lage(jetzt).brauchbar:
        uebernehmen(stand, resolver, dns_zeitgrenze)
    return stand


def uebernehmen(stand: Stand, resolver: Resolver | None = None, dns_zeitgrenze: float = DNS_ZEITGRENZE) -> None:
    """Ab hier bedient Caddy mit dem deSEC-Zertifikat: Anzeige „aktiv“ und einmalig die DNS-Prüfung."""
    stand.aktiv = True
    stand.rueckfall = None
    stand.dns_ok = dns_zeigt_hierher(stand.host, resolver, dns_zeitgrenze)


def warte_auf_zertifikat(
    stand: Stand,
    zeitgrenze: float | None = None,
    *,
    abbruch: threading.Event | None = None,
    laeuft: Callable[[], bool] | None = None,
    resolver: Resolver | None = None,
    dns_zeitgrenze: float = DNS_ZEITGRENZE,
) -> str | None:
    """Wartet, bis Caddy ein brauchbares Zertifikat in seinen Speicher gelegt hat. None bei Erfolg, sonst der Grund.

    Endet sofort, wenn `abbruch` gesetzt wird („Ohne Zertifikat starten“, Fenster schließen) oder `laeuft` False
    meldet (Caddy ist abgestürzt: Dann kommt nichts mehr).
    """
    zeitgrenze = ZEITGRENZE_START if zeitgrenze is None else zeitgrenze
    ende = time.monotonic() + zeitgrenze
    while True:
        if stand.lage().brauchbar:
            uebernehmen(stand, resolver, dns_zeitgrenze)
            return None
        if abbruch is not None and abbruch.is_set():
            return "abgebrochen"
        if laeuft is not None and not laeuft():
            return "Caddy läuft nicht mehr"
        if time.monotonic() >= ende:
            return f"keine Antwort nach {zeitgrenze:g} s, Internet prüfen"
        time.sleep(_WARTE_TAKT)
