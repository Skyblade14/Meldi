"""ELW-Anmeldungen per Passwort, die einen Einsatzwechsel überstehen (nur im Serverbetrieb, `meldi server`).

Jeder Einsatz hat seine eigene Datenbank, und ohne Einsatz gibt es keine. Deshalb stehen diese Anmeldungen zusätzlich
im gemeinsamen Datenordner. Vom Token steht hier nur der Hash, das Token selbst liegt nur im Cookie.
"""

import json
import logging
import threading
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path

from app import passwort

log = logging.getLogger(__name__)

DATEI = "elw-sitzungen.json"
_schreiben = threading.Lock()  # Lesen, Ändern und Schreiben gehören zusammen


@dataclass(frozen=True)
class ElwSitzung:
    token_hash: str
    name: str
    funktion: str
    stand: str  # mit welchem Passwort die Anmeldung entstand
    gueltig_bis: datetime


def _aus_json(eintrag: dict) -> ElwSitzung:
    texte = [eintrag[feld] for feld in ("token_hash", "name", "funktion", "stand")]
    gueltig_bis = datetime.fromisoformat(eintrag["gueltig_bis"])
    if not all(isinstance(t, str) for t in texte) or gueltig_bis.tzinfo is None:
        raise ValueError("Eintrag unbrauchbar")
    return ElwSitzung(*texte, gueltig_bis)


def _lese(data_dir: Path) -> list[ElwSitzung]:
    """Fehlend oder kaputt heißt „keine Sitzungen“: Im Zweifel meldet sich das ELW neu an."""
    try:
        return [_aus_json(e) for e in json.loads(passwort.lese_text(data_dir / DATEI))]
    except FileNotFoundError:
        return []
    except (OSError, ValueError, TypeError, KeyError) as exc:
        log.warning("ELW-Sitzungen nicht lesbar: %s", type(exc).__name__)
        return []


def _schreibe(data_dir: Path, sitzungen: list[ElwSitzung]) -> None:
    jetzt = datetime.now(UTC)
    eintraege = [
        asdict(s) | {"gueltig_bis": s.gueltig_bis.astimezone(UTC).isoformat()} for s in sitzungen if s.gueltig_bis >= jetzt
    ]
    passwort.schreibe_privat(data_dir / DATEI, json.dumps(eintraege, ensure_ascii=False))


def merke(data_dir: Path, sitzung: ElwSitzung) -> None:
    """Ersetzt einen Eintrag mit gleichem Hash."""
    with _schreiben:
        _schreibe(data_dir, [s for s in _lese(data_dir) if s.token_hash != sitzung.token_hash] + [sitzung])


def entferne(data_dir: Path, token_hash: str) -> None:
    with _schreiben:
        vorher = _lese(data_dir)
        nachher = [s for s in vorher if s.token_hash != token_hash]
        if len(nachher) != len(vorher):
            _schreibe(data_dir, nachher)


def gueltige(data_dir: Path) -> list[ElwSitzung]:
    """Nicht abgelaufen und mit dem aktuellen Passwort entstanden. Ohne gesetztes Passwort gilt keine."""
    stand, jetzt = passwort.stand(data_dir), datetime.now(UTC)
    return [s for s in _lese(data_dir) if s.stand == stand and s.gueltig_bis >= jetzt]


def finde(data_dir: Path, token_hash: str) -> ElwSitzung | None:
    return next((s for s in gueltige(data_dir) if s.token_hash == token_hash), None)
