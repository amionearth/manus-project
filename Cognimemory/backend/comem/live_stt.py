"""Fast live speech input: short clips only, no diarization.

This is deliberately separate from the archival voice_labeler pipeline
(pyannote diarization takes about a minute per minute of audio on this CPU).
"""
from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any

from .config import Config


def decode_audio(path: str | Path, sample_rate: int = 16000) -> Any:
    """Decode to mono float32 at 16 kHz.

    faster-whisper 1.2.1 passes ``metadata_errors`` to ``av.open``, which PyAV 19
    no longer accepts, so we decode here instead: soundfile for WAV/FLAC/OGG,
    PyAV (without that argument) for everything else (webm/opus/m4a).
    """
    import numpy as np

    try:
        import soundfile as sf

        data, rate = sf.read(str(path), dtype="float32", always_2d=True)
        mono = data.mean(axis=1)
        if rate != sample_rate and len(mono):
            n = int(round(len(mono) * sample_rate / rate))
            mono = np.interp(np.linspace(0, len(mono) - 1, n),
                             np.arange(len(mono)), mono).astype("float32")
        return mono
    except Exception:
        pass

    import av

    chunks = []
    with av.open(str(path), mode="r") as container:
        stream = container.streams.audio[0]
        resampler = av.AudioResampler(format="flt", layout="mono", rate=sample_rate)
        for frame in container.decode(stream):
            chunks.extend(rf.to_ndarray() for rf in resampler.resample(frame))
        chunks.extend(rf.to_ndarray() for rf in resampler.resample(None))
    if not chunks:
        return np.zeros(0, dtype="float32")
    return np.concatenate([c.reshape(-1) for c in chunks]).astype("float32")


class LiveSTT:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self._model: Any = None
        self._lock = threading.Lock()

    def _load(self) -> Any:
        with self._lock:
            if self._model is None:
                from faster_whisper import WhisperModel

                self._model = WhisperModel("small", device="cpu", compute_type="int8")
            return self._model

    def available(self) -> bool:
        try:
            import faster_whisper  # noqa: F401
        except Exception:
            return False
        return True

    def transcribe(self, audio_path: str | Path, *, max_seconds: float = 30.0) -> dict[str, Any]:
        started = time.perf_counter()
        model = self._load()
        audio = decode_audio(audio_path)
        if audio.size == 0:
            raise ValueError("could not decode audio")
        segments, info = model.transcribe(audio, beam_size=1, vad_filter=True,
                                          without_timestamps=True)
        text = " ".join(s.text.strip() for s in segments).strip()
        return {
            "text": text,
            "language": getattr(info, "language", None),
            "language_probability": getattr(info, "language_probability", None),
            "duration_s": round(float(getattr(info, "duration", 0.0) or 0.0), 2),
            "elapsed_s": round(time.perf_counter() - started, 2),
            "truncated": float(getattr(info, "duration", 0.0) or 0.0) > max_seconds,
        }
