from datetime import datetime

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, computed_field, model_validator

from app.models import Anhangart, Eingabeart, Status
from app.models.message import ist_nachgereicht


# Gilt für die Nachricht und für Uploads desselben Formulars
SENDE_ID_MUSTER = r"^[0-9A-Za-z-]{8,64}$"


class FeldEingabe(BaseModel):
    """Wie ein Feld befüllt wurde – für die Auswertung der Spracherkennung."""

    art: Eingabeart = Eingabeart.TEXT
    rohtext: str | None = Field(default=None, max_length=5000)  # unveränderte STT-Ausgabe
    modell: str | None = Field(default=None, max_length=100)
    # Nur False wird gesetzt: Text, den der Melder vor dem Absenden nicht gesehen hat (nachgereichte Aufnahme).
    geprueft: bool | None = None


class NachrichtCreate(BaseModel):
    an: str = Field(min_length=1, max_length=120)
    inhalt: str = Field(min_length=1, max_length=5000)
    erfasst_at: AwareDatetime | None = None  # Handy-Uhr, nur informativ
    abgesendet_at: AwareDatetime | None = None  # Handy-Uhr beim Tipp auf Absenden
    uhr_handy: AwareDatetime | None = None  # Handy-Uhr beim Versand, daraus folgt die Abweichung zur Serverzeit
    eingabe: dict[str, FeldEingabe] = Field(default_factory=dict, max_length=5)
    # IDs vorläufiger Uploads (Sprachaufnahmen aus /api/speech/transcribe, Fotos aus /api/uploads/foto)
    anhaenge: list[str] = Field(default_factory=list, max_length=40)
    # Je Formular vom Handy erzeugt; dieselbe ID zweimal ergibt keine zweite Nachricht.
    sende_id: str | None = Field(default=None, pattern=SENDE_ID_MUSTER)
    # Fehlt ein Anhang, wird nichts angelegt (409 mit den fehlenden IDs). Der Offline-Puffer lädt dann neu hoch.
    anhaenge_streng: bool = False

    @model_validator(mode="after")
    def _abgesendet_vor_versand(self) -> "NachrichtCreate":
        if self.abgesendet_at and self.uhr_handy and self.abgesendet_at > self.uhr_handy:
            raise ValueError("abgesendet_at liegt nach uhr_handy")
        return self


class AnhangOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    art: Anhangart
    feld: str | None
    dateiname: str
    mime: str
    groesse: int
    meta: dict


class NachrichtOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    lfd_nr: int
    von_funktion: str
    von_name: str
    an: str
    an_funktion_id: int | None
    inhalt: str
    status: Status
    erfasst_at: datetime | None
    eingang_at: datetime
    abgesendet_at: datetime | None = None
    uhr_abweichung_s: int | None = None
    eingabe: dict
    anhaenge: list[AnhangOut] = []
    # Nur in der Antwort auf das Absenden: Anhänge, die nicht (mehr) auf dem Server lagen.
    fehlende_anhaenge: int = 0

    @computed_field
    @property
    def nachgereicht(self) -> bool:
        return ist_nachgereicht(self.eingang_at, self.abgesendet_at, self.uhr_abweichung_s)


class StatusUpdate(BaseModel):
    status: Status


class AuditOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    aktion: str
    funktion: str
    name: str
    zeitpunkt: datetime
    aenderungen: dict
