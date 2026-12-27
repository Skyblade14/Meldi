"""ELW-Passwort: am Server gesetzt, gilt für alle Einsätze. Dazu die Bremse gegen Durchprobieren.

Nur Standardbibliothek und keine Importe aus `app`, damit Server, Kommandozeile und Startfenster es nutzen dürfen.
Das Passwort darf nie im Log, in der Ablage oder in der Datenbank landen.
"""

import hashlib
import hmac
import json
import logging
import os
import secrets
import threading
import time
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

log = logging.getLogger(__name__)

DATEI = "elw-passwort.json"  # {"salz": hex, "hash": hex, "stand": 32 Zeichen hex}
MIN_LAENGE, MAX_LAENGE = 12, 128
# Windows: Virenscanner und der lesende Server halten die Datei kurz offen, dann scheitert das Ersetzen.
_SPERRE_WARTEN = (0.05, 0.1, 0.2, 0.4, 0.8)
_LESEN_WARTEN = (0.01, 0.02, 0.04)  # kürzer: Gelesen wird bei jeder Anfrage
_HOECHSTENS_ADRESSEN = 1000
_gemeldet: set[str] = set()  # Lesefehler nur einmal loggen
# Eine Berechnung nach der anderen: Viele Versuche belegen so höchstens einen Kern.
_rechnet = threading.Lock()


class PasswortFehler(ValueError):
    pass


@dataclass(frozen=True)
class _Gespeichert:
    salz: bytes
    hash: bytes
    stand: str


def normal(passwort: str) -> str:
    """Umlaute kommen je nach Gerät zusammengesetzt oder zerlegt an."""
    return unicodedata.normalize("NFC", passwort)


def _hash(passwort: str, salz: bytes) -> bytes:
    with _rechnet:
        return hashlib.scrypt(normal(passwort).encode(), salt=salz, n=2**14, r=8, p=5)


def lese_text(datei: Path) -> str:
    """Wartet eine kurze Sperre ab. Auch für `elw_sitzungen.py`."""
    for warten in _LESEN_WARTEN:
        try:
            return datei.read_text(encoding="utf-8")
        except PermissionError:  # sonst wären wegen einer kurzen Sperre alle abgemeldet
            time.sleep(warten)
    return datei.read_text(encoding="utf-8")


def _lese(data_dir: Path) -> _Gespeichert | None:
    """None, wenn die Datei fehlt, unlesbar oder kaputt ist."""
    try:
        daten = json.loads(lese_text(data_dir / DATEI))
        stand = daten["stand"]
        if not isinstance(stand, str) or not stand:
            return None
        return _Gespeichert(bytes.fromhex(daten["salz"]), bytes.fromhex(daten["hash"]), stand)
    except FileNotFoundError:
        return None
    except (OSError, ValueError, TypeError, KeyError) as exc:
        if (art := type(exc).__name__) not in _gemeldet:
            _gemeldet.add(art)
            log.warning("ELW-Passwort nicht lesbar: %s", art)
        return None


def _ersetze(tmp: Path, datei: Path) -> None:
    for warten in _SPERRE_WARTEN:
        try:
            os.replace(tmp, datei)
            return
        except PermissionError:
            time.sleep(warten)
    os.replace(tmp, datei)


def schreibe_privat(datei: Path, inhalt: str) -> None:
    """Atomar und nur für den eigenen Benutzer lesbar. Auch für `elw_sitzungen.py`."""
    datei.parent.mkdir(parents=True, exist_ok=True)
    tmp = datei.with_name(f".{datei.name}.{secrets.token_hex(4)}.tmp")
    try:
        # Rechte schon beim Anlegen, sonst wäre der Hash kurz für alle lesbar. Unter Windows ohne Wirkung.
        with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as f:
            f.write(inhalt)
        _ersetze(tmp, datei)
    finally:
        tmp.unlink(missing_ok=True)


def setze(data_dir: Path, passwort: str) -> None:
    """Setzt das Passwort. Der neue `stand` beendet alle Anmeldungen, die mit dem alten entstanden sind."""
    if not MIN_LAENGE <= len(normal(passwort)) <= MAX_LAENGE:
        raise PasswortFehler(f"Das ELW-Passwort braucht {MIN_LAENGE} bis {MAX_LAENGE} Zeichen.")
    salz = secrets.token_bytes(16)
    inhalt = json.dumps({"salz": salz.hex(), "hash": _hash(passwort, salz).hex(), "stand": secrets.token_hex(16)})
    schreibe_privat(data_dir / DATEI, inhalt)


def stand(data_dir: Path) -> str | None:
    """Kennung des aktuellen Passworts. None: keins gesetzt."""
    gespeichert = _lese(data_dir)
    return gespeichert.stand if gespeichert is not None else None


def pruefe(data_dir: Path, passwort: str) -> str | None:
    """Der Stand, zu dem das Passwort passt (aus demselben Lesen), sonst None."""
    gespeichert = _lese(data_dir)
    if gespeichert is None or not hmac.compare_digest(_hash(passwort, gespeichert.salz), gespeichert.hash):
        return None
    return gespeichert.stand


@dataclass
class _Absender:
    zeiten: list[float] = field(default_factory=list)
    gesperrt_bis: float | None = None
    gemeldet: bool = False


class Passwortbremse:
    """Höchstens `grenze` Versuche in `fenster` Sekunden je Absenderadresse, danach `sperre` Sekunden Pause.

    Anders als bei den Zugangscodes (`Fehlversuche`) gilt die Sperre auch für das richtige Passwort, sonst bremst sie das
    Raten nicht. Je Adresse statt global, sonst könnte ein Handy das ELW aussperren.
    """

    def __init__(
        self, grenze: int = 5, fenster: float = 60, sperre: float = 60, uhr: Callable[[], float] = time.monotonic
    ) -> None:
        self.grenze, self.fenster, self.sperre = grenze, fenster, sperre
        self._uhr = uhr
        self._absender: dict[str, _Absender] = {}  # der älteste Versuch steht vorn
        self._lock = threading.Lock()

    def versuch(self, adresse: str) -> bool:
        """Zählt schon vor der Prüfung, sonst kämen gleichzeitige Versuche durch. False: gesperrt."""
        with self._lock:
            jetzt = self._uhr()
            eintrag = self._absender.get(adresse)
            if eintrag is not None and eintrag.gesperrt_bis is not None and jetzt < eintrag.gesperrt_bis:
                if not eintrag.gemeldet:  # nur einmal je Sperre, sonst füllt ein Gerät das Log
                    eintrag.gemeldet = True
                    log.warning("Zu viele Versuche mit dem ELW-Passwort, Absender gesperrt")
                return False
            if eintrag is None or eintrag.gesperrt_bis is not None:
                eintrag = _Absender()
            self._absender.pop(adresse, None)
            self._mache_platz(jetzt)
            eintrag.zeiten = [z for z in eintrag.zeiten if z > jetzt - self.fenster] + [jetzt]
            if len(eintrag.zeiten) >= self.grenze:
                eintrag.gesperrt_bis = jetzt + self.sperre
            self._absender[adresse] = eintrag
            return True

    def erfolg(self, adresse: str) -> None:
        with self._lock:
            self._absender.pop(adresse, None)

    def _mache_platz(self, jetzt: float) -> None:
        if len(self._absender) < _HOECHSTENS_ADRESSEN:
            return
        self._absender = {a: e for a, e in self._absender.items() if not self._abgelaufen(e, jetzt)}
        if len(self._absender) >= _HOECHSTENS_ADRESSEN:
            del self._absender[next(iter(self._absender))]

    def _abgelaufen(self, eintrag: _Absender, jetzt: float) -> bool:
        if eintrag.gesperrt_bis is not None:
            return jetzt >= eintrag.gesperrt_bis
        return eintrag.zeiten[-1] <= jetzt - self.fenster
