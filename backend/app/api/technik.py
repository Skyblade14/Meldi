from fastapi import APIRouter, Request

from app.api.deps import ElwAnmeldung
from app.config import get_settings
from app.schemas.technik import TechnikOut

router = APIRouter(prefix="/api", tags=["technik"])


@router.get("/technik", response_model=TechnikOut)
async def technik(request: Request, _: ElwAnmeldung, frisch: bool = False) -> TechnikOut:
    """Zustand der Technik für die ELW-Ansicht. `frisch` erzwingt eine neue Prüfung der Einsatzablage."""
    state = request.app.state
    return await state.technik.bericht(get_settings(), state.stt, state.notifier.anzahl, frisch)
