"""`server.json` im Datenordner: Welcher Einsatz bei `meldi server` laufen soll.

Der Server schreibt ihn bei einem Wechsel, die Aufsicht liest ihn vor jedem Start.
"""

import json
from dataclasses import asdict, dataclass
from pathlib import Path

from app.starter.ordner import gueltige_kennung, schreibe_atomar

DATEI = "server.json"


@dataclass(frozen=True)
class Serverstand:
    kennung: str | None = None
    neu_aufbauen: bool = False


def lese(data_dir: Path) -> Serverstand:
    """Fehlend, kaputt oder mit ungültiger Kennung (sie wird Teil eines Pfads): kein Einsatz."""
    try:
        daten = json.loads((data_dir / DATEI).read_text(encoding="utf-8"))
        kennung, neu_aufbauen = daten["kennung"], daten["neu_aufbauen"]
    except (OSError, ValueError, TypeError, KeyError):
        return Serverstand()
    return Serverstand(kennung, neu_aufbauen is True) if gueltige_kennung(kennung) else Serverstand()


def schreibe(data_dir: Path, stand: Serverstand) -> None:
    data_dir.mkdir(parents=True, exist_ok=True)
    schreibe_atomar(data_dir / DATEI, json.dumps(asdict(stand)))
