from datetime import datetime
from typing import Annotated

from pydantic import AfterValidator, BaseModel, Field, StringConstraints, model_validator

from app.models import Rolle
from app.passwort import MAX_LAENGE, normal
from app.schemas.felder import FunktionName, Name

Code = Annotated[str, StringConstraints(min_length=1, max_length=64)]
# Länge erst nach dem Normalisieren, wie beim Setzen: Manche Geräte schicken Umlaute zerlegt.
Passwort = Annotated[str, AfterValidator(normal), Field(min_length=1, max_length=MAX_LAENGE)]


class LoginRequest(BaseModel):
    name: Name
    rolle: Rolle
    zugang: Code | None = None  # aus dem QR-Code, siehe zugang_service
    passwort: Passwort | None = None  # nur ELW, siehe app/passwort.py
    funktion: FunktionName | None = None  # nur Beobachter dürfen sie weglassen

    @model_validator(mode="after")
    def _ein_nachweis(self) -> "LoginRequest":
        if (self.zugang is None) == (self.passwort is None):
            raise ValueError("Zugangscode oder Passwort angeben")
        if self.passwort is not None and self.rolle != Rolle.ELW:
            raise ValueError("Das Passwort gilt nur für das ELW")
        return self

    @model_validator(mode="after")
    def _funktion_setzen(self) -> "LoginRequest":
        if self.funktion is None:
            if self.rolle != Rolle.BEOBACHTER:
                raise ValueError("Funktion fehlt")
            self.funktion = "Beobachter"
        return self


class FunktionOut(BaseModel):
    id: int
    name: str


class MeOut(BaseModel):
    name: str
    rolle: Rolle
    funktion: str
    einsatz: str
    einsatz_uid: str


class AnmeldungOut(BaseModel):
    name: str
    rolle: Rolle
    funktion: str
    angemeldet_at: datetime
