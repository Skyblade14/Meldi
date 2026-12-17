from enum import StrEnum
from typing import Literal

from pydantic import AwareDatetime, BaseModel


class Stufe(StrEnum):
    """Reihenfolge = Schwere."""

    OK = "ok"
    WARNUNG = "warnung"
    FEHLER = "fehler"


Bereich = Literal["spracherkennung", "ablage", "lokal"]


class Meldung(BaseModel):
    bereich: Bereich
    stufe: Stufe
    text: str


class SpracherkennungOut(BaseModel):
    aktiv: bool
    bereit: bool
    ladefehler: bool
    modell: str | None
    warteschlange: int
    antwortzeit_s: float | None  # Mittel der letzten Erkennungen (Warten + Rechnen)
    anzahl_gemessen: int


class AblageOut(BaseModel):
    pfad: str
    beschreibbar: bool | None  # None: noch nicht geprüft
    haengt_seit_s: float | None  # Die Prüfung antwortet nicht, seit so vielen Sekunden
    frei_bytes: int | None
    gesamt_bytes: int | None
    letzter_fehler_at: AwareDatetime | None  # Letzter fehlgeschlagener Schreibvorgang beim Absenden
    letzter_erfolg_at: AwareDatetime | None


class LokalOut(BaseModel):
    pfad: str
    frei_bytes: int
    gesamt_bytes: int
    datenbank_bytes: int


class TechnikOut(BaseModel):
    stand: AwareDatetime
    stufe: Stufe  # schlechteste aller Meldungen, sonst OK
    meldungen: list[Meldung]
    spracherkennung: SpracherkennungOut
    ablage: AblageOut
    lokal: LokalOut
    verbindungen: int
    version: str | None
    laeuft_seit: AwareDatetime
