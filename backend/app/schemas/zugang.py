from datetime import datetime

from pydantic import BaseModel

from app.models import Rolle


class ZugangOut(BaseModel):
    rolle: Rolle
    link: str
    erstellt_at: datetime


class StarterZugangOut(BaseModel):
    """Für das Startfenster: Melder-QR anzeigen, ELW-Ansicht im Browser öffnen."""

    melder: str
    elw: str
