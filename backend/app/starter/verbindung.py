"""Verbindungsart (lokal oder deSEC), lokale Zertifizierungsstelle und die Texte dazu, ohne Oberfläche.

Kennt weder FastAPI noch die Datenbank. Alles, was das Startfenster über die Verbindung anzeigt oder entscheidet, liegt
hier, damit es ohne Tk testbar ist.
"""

import json
import logging
import os
import secrets
import sys
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes

from app.starter import zertifikat

log = logging.getLogger("meldi.starter")

WINDOWS = sys.platform == "win32"
EINSTELLUNGEN_DATEI = "einstellungen.json"  # `starter.json` gibt es schon je Einsatz
MARKE_CA_UEBERNAHME = "ca_uebernahme_geprueft"
CA_DATEIEN = ("root.crt", "root.key", "intermediate.crt", "intermediate.key")
CA_SCHLUESSEL = ("root.key", "intermediate.key")

NICHT_EINGERICHTET = "deSEC nicht eingerichtet, siehe Betriebsanleitung"
ERKLAERUNG = {
    "lokal": "Handys brauchen einmalig das Meldi-Zertifikat (QR-Code nach dem Start).",
    "desec": "Handys ohne Installation. Braucht Internet oder einen DNS-Eintrag im ELW-Router.",
}
HOST_UNBRAUCHBAR = "Handys erreichen diese Adresse nicht. MELDI_HOST setzen."
QR_MELDER_PLATZHALTER = "QR-Code folgt,\nsobald der Server läuft"
QR_MELDER_TEXT = (
    "Melder scannen diesen Code mit der Kamera des Handys und melden sich an. Wer angemeldet ist, kann "
    "ihn mit „Weiteren Melder hinzufügen“ vom eigenen Handy aus weitergeben.\n\nBeobachter- und ELW-Code "
    "sowie „Code ersetzen“ gibt es in der ELW-Ansicht unter „Zugang“. Den Code nicht per Messenger "
    "verschicken."
)
QR_ZERTIFIKAT_PLATZHALTER = "Zertifikat wird erzeugt…"
QR_ZERTIFIKAT_TEXT = (
    "Einmal je Handy: Code scannen, Zertifikat laden und installieren. Danach den Melder-Code scannen."
)


class Verbindung(StrEnum):
    LOKAL = "lokal"
    DESEC = "desec"

    @property
    def titel(self) -> str:
        return "Lokal" if self is Verbindung.LOKAL else "deSEC"


# --- Wahl ------------------------------------------------------------------------------------------------------


def _lese_einstellungen(data_dir: Path) -> dict:
    """Der Inhalt von `einstellungen.json`. Fehlt die Datei oder ist sie kaputt, ein leeres Dict."""
    try:
        daten = json.loads((data_dir / EINSTELLUNGEN_DATEI).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):  # JSONDecodeError und UnicodeDecodeError sind ValueErrors
        return {}
    return daten if isinstance(daten, dict) else {}


def _schreibe_einstellung(data_dir: Path, **werte: object) -> None:
    """Setzt Werte und lässt die übrigen stehen. Atomar wie `starter.json`: Ein Absturz mittendrin hinterlässt nie eine
    halbe Datei."""
    datei = data_dir / EINSTELLUNGEN_DATEI
    datei.parent.mkdir(parents=True, exist_ok=True)
    tmp = datei.with_name(f".{datei.name}.{secrets.token_hex(4)}.tmp")
    try:
        tmp.write_text(json.dumps({**_lese_einstellungen(data_dir), **werte}), encoding="utf-8")
        os.replace(tmp, datei)
    finally:
        tmp.unlink(missing_ok=True)


def lade_wahl(data_dir: Path) -> Verbindung | None:
    """Die gespeicherte Wahl. None, wenn es keine gibt oder die Datei kaputt ist (dann gilt die Vorgabe)."""
    try:
        return Verbindung(_lese_einstellungen(data_dir)["verbindung"])
    except (ValueError, KeyError, TypeError):
        return None


def speichere_wahl(data_dir: Path, wahl: Verbindung) -> None:
    _schreibe_einstellung(data_dir, verbindung=str(wahl))


def vorgabe(data_dir: Path) -> Verbindung:
    """Wie vor der Wahl: deSEC, sobald es eine `zertifikat.json` gibt."""
    return Verbindung.DESEC if (data_dir / zertifikat.EINSTELLUNGEN_DATEI).exists() else Verbindung.LOKAL


def desec_sperre(data_dir: Path) -> str | None:
    """Warum deSEC nicht wählbar ist, None wenn es geht."""
    try:
        if zertifikat.lade_einstellungen(data_dir) is None:
            return NICHT_EINGERICHTET
    except zertifikat.EinstellungsFehler as exc:
        return f"{zertifikat.EINSTELLUNGEN_DATEI} fehlerhaft: {exc}"
    return None


def wirksam(data_dir: Path, gewaehlt: Verbindung | None = None) -> Verbindung:
    """Die Verbindungsart, mit der gestartet wird. deSEC ohne brauchbare `zertifikat.json` wird zu lokal."""
    art = gewaehlt or lade_wahl(data_dir) or vorgabe(data_dir)
    if art is Verbindung.DESEC and desec_sperre(data_dir) is not None:
        return Verbindung.LOKAL
    return art


@dataclass(frozen=True)
class Auswahl:
    """Was die Startseite zeigt: die vorgewählte Art und, falls deSEC gesperrt ist, der Grund."""

    gewaehlt: Verbindung
    desec_gesperrt: str | None


def auswahl(data_dir: Path) -> Auswahl:
    return Auswahl(wirksam(data_dir), desec_sperre(data_dir))


def erklaerung(art: Verbindung, desec_gesperrt: str | None = None) -> str:
    if art is Verbindung.DESEC:
        return ERKLAERUNG["desec"]
    return ERKLAERUNG["lokal"] + (f"\n{desec_gesperrt}" if desec_gesperrt else "")


# --- Lokale Zertifizierungsstelle -------------------------------------------------------------------------------


def caddy_dir(data_dir: Path) -> Path:
    return data_dir / "caddy"


def ca_ordner(data_dir: Path) -> Path:
    return caddy_dir(data_dir) / "pki" / "authorities" / "local"


def ca_root(data_dir: Path) -> Path:
    """Das Root-Zertifikat, das die Handys installieren. Caddy legt es erst beim ersten Start an."""
    return ca_ordner(data_dir) / "root.crt"


def standard_orte() -> list[Path]:
    """Wo Caddy seine Daten ohne `storage` ablegt, in der Reihenfolge, in der sie geprüft werden."""
    orte = []
    if WINDOWS and os.environ.get("APPDATA"):
        orte.append(Path(os.environ["APPDATA"]) / "Caddy")
    if os.environ.get("XDG_DATA_HOME"):
        orte.append(Path(os.environ["XDG_DATA_HOME"]) / "caddy")
    orte.append(Path.home() / ".local" / "share" / "caddy")
    return orte


def _kopiere(quelle: Path, ziel: Path, privat: bool) -> None:
    inhalt = quelle.read_bytes()
    if privat and not WINDOWS:
        # Gleich mit 0o600 anlegen, damit der Schlüssel nie kurz für andere lesbar daliegt.
        fd = os.open(ziel, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as datei:
            datei.write(inhalt)
        ziel.chmod(0o600)  # auch wenn die Datei schon da war
    else:
        ziel.write_bytes(inhalt)


def uebernimm_alte_ca(data_dir: Path, alte_orte: list[Path] | None = None) -> Path | None:
    """Kopiert eine vorhandene CA einmalig nach `data/caddy/`, damit Handys mit installiertem Root weiter gehen.

    „Einmalig“ heißt: nur beim ersten Aufruf je Datenordner, egal ob etwas übernommen wurde. Danach steht die Marke
    `ca_uebernahme_geprueft` in `einstellungen.json`. Wer `data/caddy/` löscht, etwa bei Missbrauchsverdacht, bekommt so
    eine neue CA und nicht die alte aus dem Profil zurück.

    Gibt den Ort zurück, von dem übernommen wurde, sonst None. Fehler werden geloggt und stoppen den Start nicht, dann
    erzeugt Caddy eine neue CA. Geloggt wird nur der Pfad, nie ein Inhalt.
    """
    if _lese_einstellungen(data_dir).get(MARKE_CA_UEBERNAHME) is True:
        return None
    try:
        return _uebernimm(data_dir, standard_orte() if alte_orte is None else alte_orte)
    finally:
        try:
            _schreibe_einstellung(data_dir, **{MARKE_CA_UEBERNAHME: True})
        except OSError as exc:
            log.warning("Marke für die CA-Übernahme nicht gespeichert: %s", exc.strerror or type(exc).__name__)


def _uebernimm(data_dir: Path, alte_orte: list[Path]) -> Path | None:
    ziel = ca_ordner(data_dir)
    if (ziel / "root.crt").exists():
        return None
    for ort in alte_orte:
        quelle = ort / "pki" / "authorities" / "local"
        try:
            if not ((quelle / "root.crt").is_file() and (quelle / "root.key").is_file()):
                continue
            ziel.mkdir(parents=True, exist_ok=True)
            kopiert: list[Path] = []
            try:
                # root.crt zuletzt: Es entscheidet oben, ob schon übernommen wurde. Ein Abbruch hinterlässt so nie
                # ein Root ohne Schlüssel.
                for name in sorted(CA_DATEIEN, key=lambda n: n == "root.crt"):
                    if (quelle / name).is_file():
                        kopiert.append(ziel / name)
                        _kopiere(quelle / name, ziel / name, name in CA_SCHLUESSEL)
            except OSError:
                for datei in kopiert:
                    datei.unlink(missing_ok=True)
                raise
        except OSError as exc:
            log.warning("CA aus %s nicht übernommen: %s", ort, exc.strerror or type(exc).__name__)
            return None
        log.info("CA aus %s nach %s übernommen", ort, ziel)
        return ort
    return None


def fingerabdruck(root_crt: Path) -> str | None:
    """SHA-256 über die DER-Form wie `07:D8:B8:…`. None, wenn die Datei fehlt oder kein Zertifikat ist."""
    try:
        pem = root_crt.read_bytes()
        rohwert = x509.load_pem_x509_certificate(pem).fingerprint(hashes.SHA256())
    except (OSError, ValueError):
        return None
    return ":".join(f"{byte:02X}" for byte in rohwert)


def fingerabdruck_kurz(voll: str) -> str:
    """Erste und letzte vier Bytes, genug zum Vergleich mit der Seite auf dem Handy."""
    teile = voll.split(":")
    return voll if len(teile) <= 8 else f"{':'.join(teile[:4])}:…:{':'.join(teile[-4:])}"


# --- Anzeige im Startfenster ------------------------------------------------------------------------------------


def host_warnung(host: str) -> str | None:
    """Unter Ubuntu zeigt der Rechnername oft auf 127.0.1.1: Diese Adresse landete sonst in den QR-Codes."""
    if host == "localhost" or host.startswith("127."):
        return HOST_UNBRAUCHBAR
    return None


def adresse_text(caddy_laeuft: bool, adresse: str) -> str:
    """Die Adresse für die Handys. Ohne Caddy können sie keine öffnen, `http://localhost:8000/` hilft ihnen nicht."""
    return adresse if caddy_laeuft else "nicht erreichbar, Caddy läuft nicht"


@dataclass(frozen=True)
class CaddyZeile:
    text: str
    gelb: bool = False


def caddy_zeile(
    art: Verbindung, zertifikat_aktiv: bool, fehler: str | None, abgestuerzt: str | None
) -> CaddyZeile:
    """Die Zeile „HTTPS (Caddy)“. `abgestuerzt` ist der fertige Text bei einem Absturz, sonst None."""
    if fehler:
        return CaddyZeile(f"{fehler}: Handys erreichen den Server nicht")
    if abgestuerzt:
        return CaddyZeile(abgestuerzt)
    if art is Verbindung.DESEC and not zertifikat_aktiv:
        return CaddyZeile("läuft, lokale CA statt deSEC", gelb=True)
    return CaddyZeile(f"läuft, {art.titel}")


def zertifikat_link(host: str) -> str:
    return f"http://{host}/zertifikat"


@dataclass(frozen=True)
class QrAnsicht:
    link: str | None  # None: noch kein Code
    platzhalter: str
    text: str


def qr_ansicht(zertifikat_qr: bool, melder_link: str | None, host: str, root_crt: Path | None) -> QrAnsicht:
    """Was neben dem QR-Code steht und was er enthält, je nach dem, ob der Zertifikat-QR gewählt ist."""
    if not zertifikat_qr or root_crt is None:
        return QrAnsicht(melder_link, QR_MELDER_PLATZHALTER, QR_MELDER_TEXT)
    voll = fingerabdruck(root_crt)
    if voll is None:  # Caddy startet gerade
        return QrAnsicht(None, QR_ZERTIFIKAT_PLATZHALTER, QR_ZERTIFIKAT_TEXT)
    text = f"{QR_ZERTIFIKAT_TEXT}\n\nFingerabdruck zum Vergleich mit der Seite:\n{fingerabdruck_kurz(voll)}"
    return QrAnsicht(zertifikat_link(host), "", text)
