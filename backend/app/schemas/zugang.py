from datetime import datetime

from pydantic import BaseModel

from app.models import Rolle


class ZugangOut(BaseModel):
    rolle: Rolle
    link: str
    erstellt_at: datetime


class StarterZugangOut(BaseModel):
    """Für das Startfenster: ELW-Ansicht im Browser öffnen. Die QR-Codes zeigt die ELW-Ansicht unter »Zugang«."""

    melder: str
    elw: str
