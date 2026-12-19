"""Baut aus einer Kennung des Katalogs die passende Engine."""

import logging

from app.config import Settings
from app.stt import katalog
from app.stt.base import SpeechToText
from app.stt.engines.whisper import FasterWhisperEngine, lade_herunter as _whisper_herunter

log = logging.getLogger(__name__)


class ModellNichtVerfuegbar(Exception):
    """Unbekannte Kennung oder fehlendes Extra. Der Server startet dann ohne Spracherkennung."""


def uebergang_aktiv(settings: Settings) -> bool:
    """MELDI_STT_MODEL gilt nur, solange MELDI_STT_MODELL nicht ausdrücklich gesetzt ist."""
    return settings.stt_model is not None and "stt_modell" not in settings.model_fields_set


def gewaehltes_modell(settings: Settings) -> str:
    """Was Server und `meldi download-model` laden: Kennung aus dem Katalog, im Übergang der alte Whisper-Name."""
    return settings.stt_model if uebergang_aktiv(settings) else settings.stt_modell


def erzeuge(kennung: str, settings: Settings) -> SpeechToText:
    if uebergang_aktiv(settings):
        # Übergang: MELDI_STT_MODEL gilt wie bisher als Whisper-Name oder -Pfad, ungepinnt.
        log.warning("MELDI_STT_MODEL ist veraltet, bitte MELDI_STT_MODELL mit einer Kennung aus dem Katalog setzen")
        return _whisper(settings.stt_model, None, None, settings)
    modell = katalog.finde(kennung)
    if modell is None:
        raise ModellNichtVerfuegbar(f"Unbekanntes Sprachmodell {kennung!r}")
    if modell.engine == "whisper":
        return _whisper(modell.repo, modell.revision, modell.bisheriger_name, settings)
    raise ModellNichtVerfuegbar(f"Keine Engine {modell.engine!r} für {kennung!r}")  # fehlendes Extra kommt mit PR 2


def _whisper(name: str, revision: str | None, anzeigename: str | None, settings: Settings) -> FasterWhisperEngine:
    return FasterWhisperEngine(
        name,
        anzeigename=anzeigename,
        revision=revision,
        device=settings.stt_device,
        compute_type=settings.stt_compute_type,
        cpu_threads=settings.stt_cpu_threads,
        beam_size=settings.stt_beam_size,
        download_root=settings.models_dir,
        local_files_only=settings.stt_local_files_only,
        max_audio_seconds=settings.stt_max_audio_seconds,
    )


def lade_herunter(name: str, settings: Settings) -> str:
    """Holt ein Modell (Kennung aus dem Katalog oder eigener Whisper-Name) in den Modellordner und gibt Repo bzw.
    Name zurück. Mit Pin, wenn es im Katalog steht: dieselbe Revision, die `erzeuge()` später lädt."""
    eintrag = katalog.finde(name)
    if eintrag is not None and eintrag.engine != "whisper":
        raise ModellNichtVerfuegbar(f"Herunterladen für {name!r} gibt es noch nicht")
    repo, revision = (eintrag.repo, eintrag.revision) if eintrag else (name, None)
    _whisper_herunter(repo, revision, settings.models_dir)
    return repo
