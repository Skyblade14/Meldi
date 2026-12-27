from datetime import datetime
from typing import Annotated

from pydantic import AfterValidator, BaseModel, StringConstraints

from app.schemas.auth import Passwort
from app.schemas.felder import FunktionName, Name, einzeilig


def _nur_eine_zeile(text: str) -> str:
    if einzeilig(text) != text:
        raise ValueError("Der Einsatzname muss in eine Zeile passen")
    return text


Bezeichnung = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200), AfterValidator(_nur_eine_zeile)
]


class StatusOut(BaseModel):
    """Ohne Anmeldung lesbar, deshalb nichts über den Einsatz."""

    aktiv: bool
    einsatz_laeuft: bool
    angemeldet: bool
    start_id: str


class AnmeldenRequest(BaseModel):
    name: Name
    funktion: FunktionName
    passwort: Passwort


class VerwalterOut(BaseModel):
    name: str
    funktion: str


class HauptordnerOut(BaseModel):
    pfad: str | None
    erreichbar: bool


class EinsatzOut(BaseModel):
    kennung: str
    bezeichnung: str
    beginn: datetime | None
    nachrichten: int
    ordner: str | None
    ordner_fehlt: bool
    zuletzt: datetime | None


class EinsaetzeOut(BaseModel):
    start_id: str
    aktiv: str | None
    hinweis: str
    hauptordner: HauptordnerOut
    einsaetze: list[EinsatzOut]


class AnlegenRequest(BaseModel):
    bezeichnung: Bezeichnung
    lokal: bool = False


class FortsetzenRequest(BaseModel):
    neuer_ordner: bool = False
    lokal: bool = False


class WechselOut(BaseModel):
    kennung: str | None
    start_id: str  # die des noch laufenden Servers
