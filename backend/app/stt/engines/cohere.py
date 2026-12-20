"""Lokale Spracherkennung mit Cohere Transcribe 2.0 (Apache 2.0) über transformers und PyTorch.

torch und transformers gehören zum optionalen Extra `cohere` und werden erst in `_lade()` importiert. Ohne das Extra
startet der Server weiter, nur ohne diese Engine (`fabrik.erzeuge`). Das Modell nimmt weder Prompt noch Hotwords an,
beides wird ignoriert."""

import importlib.util
import logging
from pathlib import Path

import numpy as np

from app.stt.audio import SAMPLE_RATE
from app.stt.base import Segment, TranscribeHint
from app.stt.engine import Engine

log = logging.getLogger(__name__)

# Ohne diese Grenze schneidet generate() nach ~20 Tokens ab.
MAX_NEUE_TOKENS = 256


def extra_vorhanden() -> bool:
    """Sind torch und transformers installiert? Prüft nur, ob sie sich finden lassen, ohne sie zu importieren."""
    return all(importlib.util.find_spec(name) is not None for name in ("torch", "transformers"))


def waehle_datentyp(torch, ausdruecklich: str | None = None) -> tuple[object, str]:
    """Datentyp und Begründung. bf16 nur, wenn die CPU es nativ rechnet (`torch.cpu.get_capabilities()`: avx512_bf16
    oder amx_bf16). Emuliert (z. B. nur AVX2) ist es ~20-mal langsamer als float32. Die Wahl steht mit Grund im Log. Eine ausdrückliche Wahl (`bfloat16` oder `float32`) gilt immer."""
    if ausdruecklich == "bfloat16":
        return torch.bfloat16, "ausdrücklich gewählt"
    if ausdruecklich == "float32":
        return torch.float32, "ausdrücklich gewählt"
    if ausdruecklich:
        log.warning("compute_type %r gilt nicht für Cohere, die Engine wählt selbst", ausdruecklich)
    try:
        faehig = torch.cpu.get_capabilities()
        merkmale = [name for name in ("avx512_bf16", "amx_bf16") if faehig.get(name, False)]
    except Exception:  # Abfrage fehlt in dieser torch-Version: lieber langsam und richtig als schnell und emuliert
        log.warning("bf16-Unterstützung der CPU nicht abfragbar, nehme float32", exc_info=True)
        return torch.float32, "bf16-Abfrage nicht möglich"
    if merkmale:
        return torch.bfloat16, f"CPU rechnet bf16 nativ ({', '.join(merkmale)})"
    return torch.float32, "CPU ohne natives bf16 (weder avx512_bf16 noch amx_bf16)"


class CohereEngine(Engine):
    def __init__(
        self,
        repo: str,
        *,
        revision: str,
        anzeigename: str | None = None,
        device: str = "cpu",
        compute_type: str | None = None,
        cpu_threads: int = 0,
        download_root: Path | None = None,
        max_audio_seconds: float = 90,
    ) -> None:
        super().__init__(anzeigename or f"{repo}@{revision[:12]}", max_audio_seconds=max_audio_seconds)
        self._repo = repo
        self._revision = revision
        self._device = device
        self._compute_type = compute_type
        self._cpu_threads = cpu_threads
        self._download_root = download_root
        self._processor = None

    def _lade(self) -> None:
        import torch
        from transformers import AutoModelForSpeechSeq2Seq, AutoProcessor

        if self._cpu_threads:
            torch.set_num_threads(self._cpu_threads)
        device = self._device
        if device == "auto":
            device = "cuda" if torch.cuda.is_available() else "cpu"
        dtype, grund = waehle_datentyp(torch, self._compute_type)
        log.info("Cohere: Datentyp %s (%s), Gerät %s", str(dtype).removeprefix("torch."), grund, device)
        cache = str(self._download_root) if self._download_root else None
        # Laden nie über das Netz: Herunterladen ist eine ausdrückliche Handlung des Betreibers.
        gemeinsam = {"revision": self._revision, "cache_dir": cache, "local_files_only": True}
        self._processor = AutoProcessor.from_pretrained(self._repo, **gemeinsam)
        modell = AutoModelForSpeechSeq2Seq.from_pretrained(
            self._repo, dtype=dtype, device_map=device, attn_implementation="eager", **gemeinsam
        )
        modell.eval()
        self._model = modell

    def _erkenne(self, audio: np.ndarray, hint: TranscribeHint) -> tuple[str, list[Segment], list[Segment]]:
        import torch

        eingabe = self._processor.apply_transcription_request(audio, language="de").to(
            self._model.device, dtype=self._model.dtype
        )
        with torch.inference_mode():
            ausgabe = self._model.generate(**eingabe, max_new_tokens=MAX_NEUE_TOKENS)
        text = self._processor.decode(
            ausgabe, skip_special_tokens=True, audio_chunk_index=eingabe["audio_chunk_index"]
        )[0].strip()
        # Das Modell liefert keine Segmente mit no_speech_prob, also einen Block über die ganze Aufnahme.
        segmente = [Segment(0.0, len(audio) / SAMPLE_RATE, text, 0.0, 0.0)] if text else []
        return text, segmente, []
