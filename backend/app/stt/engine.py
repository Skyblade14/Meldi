"""Basisklasse aller Engines. Sie übernimmt alles Gemeinsame, eine Engine schreibt nur „laden“ und „erkennen“.

Erkennungen laufen nacheinander in einem Worker-Thread, weil sich parallele Läufe auf der CPU nur gegenseitig
ausbremsen."""

import asyncio
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import numpy as np

from app.stt.audio import SAMPLE_RATE, decode_audio
from app.stt.base import AudioTooLongError, Segment, Transcript, TranscribeHint
from app.stt.postprocess import clean_text, entferne_wiederholungen

log = logging.getLogger(__name__)


class Engine:
    def __init__(self, model_name: str, *, max_audio_seconds: float = 90) -> None:
        self._model_name = model_name
        self._max_audio_seconds = max_audio_seconds
        self._model = None
        self._load_lock = threading.Lock()
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="stt")
        self._pending = 0

    @property
    def model_name(self) -> str:
        return self._model_name

    @property
    def ready(self) -> bool:
        return self._model is not None

    @property
    def pending(self) -> int:
        return self._pending

    def _lade(self) -> None:
        """Lädt das Modell und legt es in `self._model` ab."""
        raise NotImplementedError

    def _erkenne(self, audio: np.ndarray, hint: TranscribeHint) -> tuple[str, list[Segment], list[Segment]]:
        """Liefert den Rohtext sowie die behaltenen und die verworfenen Segmente."""
        raise NotImplementedError

    def load(self) -> None:
        with self._load_lock:
            if self._model is not None:
                return
            started = time.perf_counter()
            self._lade()
            log.info("Modell %s geladen in %.1f s", self._model_name, time.perf_counter() - started)

    async def transcribe(self, audio: bytes, hint: TranscribeHint) -> Transcript:
        loop = asyncio.get_running_loop()
        queued = time.perf_counter()
        self._pending += 1
        try:
            return await loop.run_in_executor(self._executor, self.transcribe_sync, audio, hint, queued)
        finally:
            self._pending -= 1

    def transcribe_sync(self, audio: bytes | np.ndarray, hint: TranscribeHint, queued: float | None = None) -> Transcript:
        started = time.perf_counter()
        self.load()
        samples = decode_audio(audio, self._max_audio_seconds) if isinstance(audio, bytes) else audio
        audio_seconds = len(samples) / SAMPLE_RATE
        if audio_seconds > self._max_audio_seconds:
            raise AudioTooLongError(f"Aufnahme zu lang ({audio_seconds:.0f} s, max. {self._max_audio_seconds:.0f} s)")

        raw_text, kept, dropped = self._erkenne(samples, hint)
        text = clean_text(" ".join(s.text for s in kept))
        if hint.field == "an":
            text = entferne_wiederholungen(text)
        return Transcript(
            text=text,
            raw_text=raw_text,
            model=self._model_name,
            audio_seconds=round(audio_seconds, 2),
            processing_seconds=round(time.perf_counter() - started, 3),
            queue_seconds=round(started - queued, 3) if queued else 0.0,
            segments=kept,
            dropped_segments=dropped,
        )
