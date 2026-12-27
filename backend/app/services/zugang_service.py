"""Zugangscodes je Einsatz und Rolle, verteilt per QR-Code.

Ein Code darf nie im Log, in der Ablage oder im Browser-Speicher landen. Logeinträge nennen nur Rolle und Person.
"""

import logging
import secrets
import threading
import time
from collections import deque
from collections.abc import Callable

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.db import utcnow
from app.models import Anmeldung, Einsatz, Rolle, Zugang
from app.services import ablage
from app.services.auth_service import aktiver_einsatz, kein_einsatz

log = logging.getLogger(__name__)

# 128 Bit Zufall, als base64url 22 Zeichen. Raten ist damit aussichtslos.
CODE_BYTES = 16
# Reihenfolge der Anzeige. Der ELW-Code ist intern: Er geht nur ans Startfenster und an `meldi zugang`.
ROLLEN = (Rolle.MELDER, Rolle.BEOBACHTER, Rolle.ELW)
# Wer welche Codes zeigen darf: Melder holen weitere Melder dazu, Beobachter nur das ELW. Den ELW-Code zeigt niemand, sonst
# gäbe ein Foto des Bildschirms ELW-Rechte weiter. Weitere ELW-Plätze nehmen das ELW-Passwort.
WEITERGABE: dict[Rolle, tuple[Rolle, ...]] = {
    Rolle.ELW: (Rolle.MELDER, Rolle.BEOBACHTER),
    Rolle.MELDER: (Rolle.MELDER,),
    Rolle.BEOBACHTER: (),
}

UNGUELTIG = "Zugangscode ungültig oder ersetzt. Bitte den QR-Code im ELW neu scannen."


class ZugangError(Exception):
    """Code passt nicht. `fehlversuch` ist falsch, wenn nur die Ansicht nicht zum (gültigen) Code passt."""

    def __init__(self, meldung: str, *, fehlversuch: bool = True) -> None:
        super().__init__(meldung)
        self.fehlversuch = fehlversuch


def _neuer_code() -> str:
    return secrets.token_urlsafe(CODE_BYTES)


def aktive(db: Session, einsatz_id: int) -> dict[Rolle, Zugang]:
    zugaenge = db.scalars(select(Zugang).where(Zugang.einsatz_id == einsatz_id, Zugang.ersetzt_at.is_(None)))
    return {z.rolle: z for z in zugaenge}


def sicherstellen(db: Session, einsatz: Einsatz) -> dict[Rolle, Zugang]:
    """Legt fehlende Codes an. Auch für Einsatz-Datenbanken aus der Zeit vor den Codes."""
    vorhanden = aktive(db, einsatz.id)
    fehlen = [r for r in ROLLEN if r not in vorhanden]
    if fehlen:
        for rolle in fehlen:
            vorhanden[rolle] = Zugang(einsatz_id=einsatz.id, rolle=rolle, code=_neuer_code())
            db.add(vorhanden[rolle])
        db.commit()
    return vorhanden


def pruefen(db: Session, code: str, rolle: Rolle | None = None) -> Zugang:
    """Gültiger Code des aktiven Einsatzes, der `rolle` erlaubt. Ohne `rolle` genügt ein gültiger Code."""
    einsatz = aktiver_einsatz(db)
    if einsatz is None:
        raise ZugangError(kein_einsatz(), fehlversuch=False)
    treffer = None
    for zugang in aktive(db, einsatz.id).values():
        # Alle Codes vergleichen, ohne vorzeitiges Ende, damit die Laufzeit nichts verrät.
        if secrets.compare_digest(zugang.code.encode(), code.encode()):
            treffer = zugang
    if treffer is None:
        raise ZugangError(UNGUELTIG)
    if rolle is not None and not treffer.erlaubt(rolle):
        raise ZugangError("Dieser QR-Code gilt nicht für diese Ansicht.", fehlversuch=False)
    return treffer


def ersetzen(db: Session, einsatz_id: int, rolle: Rolle, durch: Anmeldung) -> tuple[Zugang, list[int]]:
    """Neuer Code für `rolle`. Alle Anmeldungen mit dem alten Code enden, außer der von `durch`.

    Gibt den neuen Code und die IDs der beendeten Anmeldungen zurück, damit die API deren Live-Kanäle trennt.
    """
    jetzt = utcnow()
    # Das UPDATE zuerst: Es holt sich die Schreibsperre, zwei gleichzeitige Ersetzungen laufen so nacheinander.
    alte = list(
        db.scalars(
            update(Zugang)
            .where(Zugang.einsatz_id == einsatz_id, Zugang.rolle == rolle, Zugang.ersetzt_at.is_(None))
            .values(ersetzt_at=jetzt, ersetzt_von_anmeldung_id=durch.id)
            .returning(Zugang.id)
        )
    )
    neu = Zugang(einsatz_id=einsatz_id, rolle=rolle, code=_neuer_code())
    db.add(neu)
    db.flush()
    beendet = list(
        db.scalars(
            select(Anmeldung).where(
                Anmeldung.zugang_id.in_(alte), Anmeldung.id != durch.id, Anmeldung.abgemeldet_at.is_(None)
            )
        )
    )
    for anmeldung in beendet:
        anmeldung.abgemeldet_at = jetzt
    if durch.zugang_id in alte:
        durch.zugang_id = neu.id  # die eigene Anmeldung hängt fortan am neuen Code
    db.commit()
    for anmeldung in beendet:
        ablage.verwerfen(anmeldung.id)  # nicht abgesendete Aufnahmen und Fotos, wie beim Abmelden
    log.warning(
        "Zugangscode %s ersetzt durch %s (%s), %d Anmeldungen beendet",
        rolle.value, durch.user.name, durch.funktion, len(beendet),
    )
    return neu, [a.id for a in beendet]


def link(zugang: Zugang, adresse: str) -> str:
    """Das Fragment schickt der Browser nie an den Server, der Code landet also in keinem Zugriffslog."""
    return f"{adresse.rstrip('/')}/{zugang.rolle.value}/#z={zugang.code}"


def links(zugaenge: dict[Rolle, Zugang], adresse: str) -> dict[Rolle, str]:
    return {rolle: link(z, adresse) for rolle, z in zugaenge.items()}


class Fehlversuche:
    """Zählt falsche Codes für alle Absender zusammen.

    Global statt je IP: Hinter dem Reverse Proxy kommt jede Anfrage vom Proxy. Nach `grenze` falschen Codes innerhalb von
    `fenster` Sekunden wird jeder weitere falsche Code `sperre` Sekunden lang mit 429 abgewiesen und nicht mehr
    einzeln geloggt. Gültige Codes kommen weiter durch, sonst könnte jedes Gerät im Netz die Anmeldung für alle
    blockieren. Bei 128 Bit ist Raten ohnehin aussichtslos, die Grenze macht Angriffe vor allem im Log sichtbar.
    """

    def __init__(
        self, grenze: int = 20, fenster: float = 60, sperre: float = 60, uhr: Callable[[], float] = time.monotonic
    ) -> None:
        self.grenze, self.fenster, self.sperre = grenze, fenster, sperre
        self._uhr = uhr
        self._zeiten: deque[float] = deque()
        self._gesperrt_bis = 0.0
        self._lock = threading.Lock()

    def zaehle(self) -> bool:
        """Einen falschen Code zählen. True, wenn die Grenze erreicht ist und die Anfrage 429 bekommt."""
        with self._lock:
            jetzt = self._uhr()
            if jetzt < self._gesperrt_bis:
                return True
            self._zeiten.append(jetzt)
            while self._zeiten and self._zeiten[0] <= jetzt - self.fenster:
                self._zeiten.popleft()
            if len(self._zeiten) <= self.grenze:
                log.info("Falscher Zugangscode (%d in %.0f s)", len(self._zeiten), self.fenster)
                return False
            self._gesperrt_bis = jetzt + self.sperre
            self._zeiten.clear()
        log.warning(
            "Mehr als %d falsche Zugangscodes in %.0f s. Weitere werden %.0f s lang abgewiesen.",
            self.grenze, self.fenster, self.sperre,
        )
        return True
