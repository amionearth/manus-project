"""Speech to text with faster-whisper (int8, CPU) and word timestamps."""
from __future__ import annotations

import logging

import numpy as np

log = logging.getLogger("voice_labeler.stt")


def transcribe(model, audio: np.ndarray, cfg) -> dict:
    """Return {"words": [...], "text": str, "language": str}."""
    language = cfg.get("stt.language")
    segments, info = model.transcribe(
        audio,
        beam_size=int(cfg.get("stt.beam_size", 5)),
        language=language,
        word_timestamps=bool(cfg.get("stt.word_timestamps", True)),
        vad_filter=bool(cfg.get("stt.vad_filter", False)),
        condition_on_previous_text=bool(cfg.get("stt.condition_on_previous_text", False)),
    )
    words: list[dict] = []
    texts: list[str] = []
    for seg in segments:  # generator: this is where the work happens
        texts.append(seg.text)
        for w in seg.words or []:
            if w.word is None:
                continue
            words.append({"start": float(w.start), "end": float(w.end), "word": w.word})
    log.info("stt: %d words, language=%s", len(words), getattr(info, "language", "?"))
    return {
        "words": words,
        "text": "".join(texts).strip(),
        "language": getattr(info, "language", None),
        "language_probability": float(getattr(info, "language_probability", 0.0) or 0.0),
    }
