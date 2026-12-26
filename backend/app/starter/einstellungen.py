"""`einstellungen.json` im Datenordner lesen und schreiben, ohne Oberfläche.

Kennt weder FastAPI noch die Datenbank. Das Startfenster und `proxy.py` lesen hier, ohne voneinander zu wissen.
"""

import json
import os
import secrets
from pathlib import Path

EINSTELLUNGEN_DATEI = "einstellungen.json"  # `starter.json` gibt es schon je Einsatz
QR_HINWEIS = (
    "QR-Codes für die Handys (Melder und Beobachter) gibt es in der ELW-Ansicht unter "
    "»Zugang«, dort auch zum Drucken. Codes nicht per Messenger verschicken. "
    "Weitere ELW-Plätze melden sich mit dem ELW-Passwort an."
)


def lese_einstellungen(data_dir: Path) -> dict:
    """Der Inhalt von `einstellungen.json`. Fehlt die Datei oder ist sie kaputt, ein leeres Dict."""
    try:
        daten = json.loads((data_dir / EINSTELLUNGEN_DATEI).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):  # JSONDecodeError und UnicodeDecodeError sind ValueErrors
        return {}
    return daten if isinstance(daten, dict) else {}


def schreibe_einstellung(data_dir: Path, **werte: object) -> None:
    """Setzt Werte und lässt die übrigen stehen. Atomar wie `starter.json`: Ein Absturz mittendrin hinterlässt nie eine
    halbe Datei."""
    datei = data_dir / EINSTELLUNGEN_DATEI
    datei.parent.mkdir(parents=True, exist_ok=True)
    tmp = datei.with_name(f".{datei.name}.{secrets.token_hex(4)}.tmp")
    try:
        tmp.write_text(json.dumps({**lese_einstellungen(data_dir), **werte}), encoding="utf-8")
        os.replace(tmp, datei)
    finally:
        tmp.unlink(missing_ok=True)
