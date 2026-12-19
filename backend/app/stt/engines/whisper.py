"""Lokale Spracherkennung mit faster-whisper (CTranslate2). Läuft komplett offline auf dem ELW-Rechner."""

from pathlib import Path

import numpy as np

from app.stt.base import Segment, TranscribeHint
from app.stt.engine import Engine
from app.stt.postprocess import is_hallucinated_segment


def lade_herunter(name: str, revision: str | None, ziel: Path) -> None:
    """Holt die Dateien eines Whisper-Modells in den Modellordner, ohne es zu laden. Derselbe Cache und dieselbe
    Revision wie beim Laden mit local_files_only."""
    from faster_whisper.utils import download_model

    download_model(name, cache_dir=str(ziel), revision=revision)


class FasterWhisperEngine(Engine):
    def __init__(
        self,
        model: str,
        *,
        revision: str | None = None,
        anzeigename: str | None = None,
        device: str = "cpu",
        compute_type: str = "int8",
        cpu_threads: int = 0,
        beam_size: int = 5,
        download_root: Path | None = None,
        local_files_only: bool = False,
        max_audio_seconds: float = 90,
    ) -> None:
        super().__init__(anzeigename or model, max_audio_seconds=max_audio_seconds)
        self._lade_name = model
        self._revision = revision
        self._device = device
        self._compute_type = compute_type
        self._cpu_threads = cpu_threads
        self._beam_size = beam_size
        self._download_root = download_root
        self._local_files_only = local_files_only

    def _lade(self) -> None:
        from faster_whisper import WhisperModel  # erst hier, damit der Import nur beim Laden Zeit kostet

        self._model = WhisperModel(
            self._lade_name,
            device=self._device,
            compute_type=self._compute_type,
            cpu_threads=self._cpu_threads,
            download_root=str(self._download_root) if self._download_root else None,
            local_files_only=self._local_files_only,
            revision=self._revision,
        )

    def _erkenne(self, audio: np.ndarray, hint: TranscribeHint) -> tuple[str, list[Segment], list[Segment]]:
        segments_iter, _info = self._model.transcribe(
            audio,
            language="de",
            task="transcribe",
            beam_size=self._beam_size,
            initial_prompt=hint.prompt,
            hotwords=hint.hotwords,
            # Kurze Diktate: kein Kontext-Übertrag zwischen Segmenten, das reduziert Wiederholungen.
            condition_on_previous_text=False,
            vad_filter=True,
            vad_parameters={"min_silence_duration_ms": 500, "speech_pad_ms": 300},
        )
        kept: list[Segment] = []
        dropped: list[Segment] = []
        for s in segments_iter:
            seg = Segment(s.start, s.end, s.text.strip(), s.avg_logprob, s.no_speech_prob)
            (dropped if is_hallucinated_segment(seg) else kept).append(seg)
        raw_text = " ".join(s.text for s in kept + dropped if s.text)
        return raw_text, kept, dropped
