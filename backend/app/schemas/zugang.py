from datetime import datetime

from pydantic import BaseModel

from app.models import Rolle


class ZugangOut(BaseModel):
    rolle: Rolle
    link: str
    erstellt_at: datetime


class ZertifikatZugangOut(BaseModel):
    """Root-Zertifikat der lokalen CA für die Handys. Fingerabdruck None: Caddy hat es noch nicht erzeugt."""

    link: str
    fingerabdruck: str | None


class StarterZugangOut(BaseModel):
    """Für das Startfenster: ELW-Ansicht im Browser öffnen. Die QR-Codes zeigt die ELW-Ansicht unter »Zugang«."""

    melder: str
    elw: str
