"""Dekodierung der Aufnahmen. Gemeinsam für alle Engines."""

import io

import av
import numpy as np

from app.stt.base import AudioDecodeError, AudioTooLongError

SAMPLE_RATE = 16_000


def decode_audio(audio: bytes, max_seconds: float | None = None) -> np.ndarray:
    """Dekodiert webm/opus (Android), mp4/aac (iOS), ogg, wav … zu 16 kHz mono float32.

    Eigene Implementierung statt faster_whisper.decode_audio, weil diese mit PyAV >= 15 nicht mehr läuft.
    PyAV bringt die FFmpeg-Bibliotheken mit – unter Windows ist keine separate Installation nötig.

    Mit `max_seconds` bricht das Dekodieren ab, sobald die Aufnahme länger wird: Eine kleine Datei kann Stunden
    Stille enthalten, die sonst erst ganz im Speicher läge.
    """
    try:
        with av.open(io.BytesIO(audio), mode="r") as container:
            resampler = av.AudioResampler(format="s16", layout="mono", rate=SAMPLE_RATE)
            chunks = []
            anzahl = 0

            def sammle(frame: av.AudioFrame | None) -> None:
                nonlocal anzahl
                for f in resampler.resample(frame):
                    anzahl += f.samples
                    if max_seconds is not None and anzahl > max_seconds * SAMPLE_RATE:
                        raise AudioTooLongError(f"Aufnahme zu lang (max. {max_seconds:.0f} s)")
                    chunks.append(f.to_ndarray())

            for frame in container.decode(audio=0):
                sammle(frame)
            sammle(None)  # Puffer leeren
    except (av.FFmpegError, IndexError, ValueError) as exc:
        raise AudioDecodeError(str(exc)) from exc
    if not chunks:
        raise AudioDecodeError("Keine Audiodaten gefunden")
    return np.concatenate(chunks, axis=1).reshape(-1).astype(np.float32) / 32768.0
