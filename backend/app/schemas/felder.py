"""Textfelder, die vom Handy kommen und in `nachricht.txt` landen."""

import re
from typing import Annotated

from pydantic import BeforeValidator, StringConstraints

# Alle Steuerzeichen samt Zeilentrennern. Der Tabulator bleibt: Er lässt sich eintippen und erzeugt keine neue Zeile.
_STEUERZEICHEN = re.compile("[\x00-\x08\x0a-\x1f\x7f-\x9f\u2028\u2029]+")


def einzeilig(text: str) -> str:
    """Ersetzt statt abzulehnen: Die Nachricht soll ankommen, und ein unsichtbares Zeichen fände der Melder nicht."""
    return _STEUERZEICHEN.sub(" ", text)


def _einzeilig_wenn_text(wert: object) -> object:
    return einzeilig(wert) if isinstance(wert, str) else wert


def _einzeiliges_feld(max_length: int) -> object:
    # Reihenfolge zählt: Nur mit BeforeValidator hinten greift min_length erst nach dem Entfernen der Ränder.
    return Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=1, max_length=max_length),
        BeforeValidator(_einzeilig_wenn_text),
    ]


An = _einzeiliges_feld(120)
Name = _einzeiliges_feld(100)
FunktionName = _einzeiliges_feld(80)
# Mehrzeilig erlaubt
Inhalt = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=5000)]
