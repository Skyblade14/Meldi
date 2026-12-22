"""Plätze für laufende und wartende Erkennungen.

Erkannt wird nacheinander. Ohne Grenze könnte ein einzelnes Gerät beliebig viele Aufnahmen einreihen, die alle im
Speicher warten und alle anderen aufhalten.

Läuft nur im Event-Loop: Zwischen Prüfen und Zählen wird nicht gewartet, deshalb braucht es keine Sperre.
"""

from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager

# Bei rund 3 s je Aufnahme sind 12 Plätze etwa 36 s, das Handy wartet höchstens 60 s.
MAX_GESAMT = 12
MAX_JE_ANMELDUNG = 3


class WarteschlangeVoll(Exception):
    pass


class Erkennungen:
    def __init__(self, gesamt: int = MAX_GESAMT, je_anmeldung: int = MAX_JE_ANMELDUNG) -> None:
        self._gesamt = gesamt
        self._je_anmeldung = je_anmeldung
        self._belegt: Counter[int] = Counter()

    @contextmanager
    def belege(self, anmeldung_id: int) -> Iterator[None]:
        if self._belegt.total() >= self._gesamt or self._belegt[anmeldung_id] >= self._je_anmeldung:
            raise WarteschlangeVoll
        self._belegt[anmeldung_id] += 1
        try:
            yield
        finally:
            self._belegt[anmeldung_id] -= 1
            if not self._belegt[anmeldung_id]:
                del self._belegt[anmeldung_id]
