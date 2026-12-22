import json
import logging
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile, status
from fastapi.concurrency import run_in_threadpool

from app.api.deps import DB, MeldeAnmeldung
from app.config import get_settings
from app.schemas.message import SENDE_ID_MUSTER
from app.services import ablage
from app.services.erkennungen import WarteschlangeVoll
from app.schemas.speech import FunktionVorschlag, TranscribeOut
from app.stt.base import AudioDecodeError, AudioTooLongError, SpeechToText, TranscribeHint, Transcript
from app.stt.postprocess import match_funktion
from app.stt.vocabulary import hint_for_field

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/speech", tags=["speech"])


def _stt(request: Request) -> SpeechToText | None:
    return request.app.state.stt


@router.post("/transcribe", response_model=TranscribeOut)
async def transcribe(
    request: Request,
    anmeldung: MeldeAnmeldung,
    db: DB,
    audio: Annotated[UploadFile, File()],
    field: Annotated[Literal["an", "inhalt"], Form()],
    aufnahme: Annotated[str, Form(max_length=500)] = "",
    sende_id: Annotated[str | None, Form(pattern=SENDE_ID_MUSTER)] = None,
) -> TranscribeOut:
    stt = _stt(request)
    if stt is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Spracherkennung ist deaktiviert")

    settings = get_settings()
    anmeldung_id, eigene_funktion = anmeldung.id, anmeldung.funktion
    funktionen = [(f.id, f.name, f.alias_liste) for f in anmeldung.einsatz.funktionen]
    # Die Erkennung dauert und wartet in der Schlange. Bis dahin die DB-Verbindung zurückgeben, sonst ist der Pool mit
    # wartenden Aufnahmen belegt und niemand kommt mehr durch. Ab hier keine ORM-Objekte mehr anfassen.
    db.close()

    hint = hint_for_field(field, [v for _, name, aliase in funktionen for v in (name, *aliase)])
    try:
        with request.app.state.erkennungen.belege(anmeldung_id):
            data, result = await _lies_und_erkenne(stt, audio, hint, settings.stt_max_upload_bytes, anmeldung_id)
    except WarteschlangeVoll:
        # 503 statt 429: Das Handy behält bei Status ab 500 einen gesprochenen Inhalt und erkennt ihn später.
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "Zu viele Aufnahmen warten auf die Erkennung"
        ) from None

    request.app.state.technik.merke_erkennung(result)
    log.info(
        "STT %s: %.1fs Audio in %.2fs (+%.2fs Warten), Modell %s",
        field, result.audio_seconds, result.processing_seconds, result.queue_seconds, result.model,
    )
    if settings.stt_keep_audio:
        _keep_audio(data, audio.content_type, field, eigene_funktion, aufnahme, result)

    aufnahme_id = None
    if result.text:
        # Für die Einsatzablage; landet erst beim Absenden bei der Nachricht.
        ext = _EXT.get((audio.content_type or "").split(";")[0].strip().lower(), "bin")
        try:
            aufnahme_id = await run_in_threadpool(
                ablage.vormerken,
                anmeldung_id, art="audio", feld=field, ext=ext, data=data, sende_id=sende_id,
                meta={"text": result.text, "rohtext": result.raw_text, "modell": result.model,
                      "audio_sekunden": round(result.audio_seconds, 1)},
            )
        except ablage.SpeicherVoll as exc:
            raise HTTPException(status.HTTP_507_INSUFFICIENT_STORAGE, str(exc)) from None

    vorschlaege = []
    if field == "an" and result.text:
        vorschlaege = [
            FunktionVorschlag(**m.__dict__)
            for m in match_funktion(result.text, funktionen)
        ]
    return TranscribeOut(
        text=result.text,
        rohtext=result.raw_text,
        modell=result.model,
        audio_sekunden=result.audio_seconds,
        verarbeitung_sekunden=result.processing_seconds,
        warte_sekunden=result.queue_seconds,
        vorschlaege=vorschlaege,
        aufnahme_id=aufnahme_id,
    )


async def _lies_und_erkenne(
    stt: SpeechToText, audio: UploadFile, hint: TranscribeHint, maximum: int, anmeldung_id: int
) -> tuple[bytes, Transcript]:
    data = await audio.read(maximum + 1)
    if len(data) > maximum:
        raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, "Aufnahme zu groß")
    if not data:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Leere Aufnahme")
    try:
        # Vor der Erkennung, sonst rechnet der ELW umsonst.
        await run_in_threadpool(ablage.pruefe_platz, anmeldung_id, len(data))
    except ablage.SpeicherVoll as exc:
        raise HTTPException(status.HTTP_507_INSUFFICIENT_STORAGE, str(exc)) from None
    try:
        return data, await stt.transcribe(data, hint)
    except AudioDecodeError:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Audioformat nicht lesbar") from None
    except AudioTooLongError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from None
    except Exception:
        log.exception("Spracherkennung fehlgeschlagen")
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Spracherkennung nicht verfügbar – bitte tippen") from None


_EXT = {"audio/webm": "webm", "audio/mp4": "m4a", "audio/ogg": "ogg", "audio/wav": "wav", "audio/x-wav": "wav"}


def _keep_audio(
    data: bytes, content_type: str | None, field: str, funktion: str, aufnahme: str, result: Transcript
) -> None:
    """Nur Testphase: Aufnahme + Erkennung ablegen, damit sie später als Benchmark-Material dient."""
    audio_dir = get_settings().audio_dir
    audio_dir.mkdir(parents=True, exist_ok=True)
    stem = f"{datetime.now():%Y%m%d-%H%M%S-%f}_{field}"
    ext = _EXT.get((content_type or "").split(";")[0], "bin")
    (audio_dir / f"{stem}.{ext}").write_bytes(data)
    meta = {
        "field": field, "funktion": funktion, "aufnahme": aufnahme,  # Profil + Spur-Einstellungen des Browsers
        "model": result.model, "text": result.text, "raw_text": result.raw_text,
    }
    (audio_dir / f"{stem}.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
