"""Dekodierung der Aufnahmen. Gemeinsam für alle Engines."""

import io

import av
import numpy as np

from app.stt.base import AudioDecodeError

SAMPLE_RATE = 16_000


def decode_audio(audio: bytes) -> np.ndarray:
    """Dekodiert webm/opus (Android), mp4/aac (iOS), ogg, wav … zu 16 kHz mono float32.

    Eigene Implementierung statt faster_whisper.decode_audio, weil diese mit PyAV >= 15 nicht mehr läuft.
    PyAV bringt die FFmpeg-Bibliotheken mit – unter Windows ist keine separate Installation nötig.
    """
    try:
        with av.open(io.BytesIO(audio), mode="r") as container:
            resampler = av.AudioResampler(format="s16", layout="mono", rate=SAMPLE_RATE)
            chunks = []
            for frame in container.decode(audio=0):
                chunks += [f.to_ndarray() for f in resampler.resample(frame)]
            chunks += [f.to_ndarray() for f in resampler.resample(None)]  # Puffer leeren
    except (av.FFmpegError, IndexError, ValueError) as exc:
        raise AudioDecodeError(str(exc)) from exc
    if not chunks:
        raise AudioDecodeError("Keine Audiodaten gefunden")
    return np.concatenate(chunks, axis=1).reshape(-1).astype(np.float32) / 32768.0
