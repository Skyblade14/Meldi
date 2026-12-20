from fastapi import APIRouter, Request
from pydantic import BaseModel

from app.stt import katalog

router = APIRouter(prefix="/api", tags=["health"])


class HealthOut(BaseModel):
    ok: bool
    stt_bereit: bool
    stt_fehler: bool  # Das Modell konnte nicht geladen werden
    stt_modell: str | None  # Anzeigename des Modells, None ohne Spracherkennung


@router.get("/health", response_model=HealthOut)
def health(request: Request) -> HealthOut:
    """Für das Startfenster. Ohne Anmeldung, deshalb nichts über den Einsatz."""
    stt = request.app.state.stt
    bereit = stt is not None and stt.ready
    # Bereit hat Vorrang: Die Engine lädt bei der nächsten Erkennung erneut, ein alter Ladefehler gilt dann nicht mehr.
    return HealthOut(
        ok=True,
        stt_bereit=bereit,
        stt_fehler=request.app.state.technik.stt_ladefehler and not bereit,
        stt_modell=(katalog.anzeigename_fuer(stt.model_name) or stt.model_name) if stt is not None else None,
    )
