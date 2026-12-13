"""Speaker embeddings from diarized segments.

For one diarized speaker, every clean segment in the file is embedded and the
embeddings are averaged with duration weights (the spec's "combine ALL segments
of one speaker in the file into one embedding"). Segments that overlap another
speaker are skipped, because mixed speech would pollute the voiceprint.
"""
from __future__ import annotations

import logging
from typing import Iterable

import numpy as np

from .db import merge_embeddings, normalize

log = logging.getLogger("voice_labeler.embeddings")


def turn_overlaps(turn: tuple[float, float], others: Iterable[tuple[float, float]], min_overlap_s: float) -> bool:
    s, e = turn
    for os_, oe in others:
        overlap = min(e, oe) - max(s, os_)
        if overlap >= min_overlap_s:
            return True
    return False


class SpeakerEmbedder:
    def __init__(self, cfg, models):
        self.cfg = cfg
        self.models = models
        self._dim: int | None = None

    def _embed_segment(self, file, start: float, end: float) -> np.ndarray:
        from pyannote.core import Segment

        inference = self.models.embedding_inference()
        result = inference.crop(file, Segment(start, end))
        # pyannote versions differ: plain ndarray or (embedding, duration)
        vec = result[0] if isinstance(result, tuple) else result
        arr = np.asarray(vec, dtype=np.float32).ravel()
        return arr

    def embed_speaker(self, file, segments: list[tuple[float, float]], all_segments: list[tuple[float, float]]) -> tuple[np.ndarray | None, float]:
        """Duration-weighted embedding of one speaker's segments.

        Returns (embedding or None, seconds of clean speech actually used).
        """
        min_len = float(self.cfg.get("embedding.min_segment_s", 0.25))
        overlap_min = float(self.cfg.get("utterances.overlap_min_s", 0.3))
        vectors: list[np.ndarray] = []
        weights: list[float] = []
        for start, end in segments:
            dur = end - start
            if dur < min_len:
                continue
            others = [(s, e) for (s, e) in all_segments if not (abs(s - start) < 1e-6 and abs(e - end) < 1e-6)]
            if turn_overlaps((start, end), others, overlap_min):
                continue
            try:
                vec = self._embed_segment(file, start, end)
            except Exception as exc:  # noqa: BLE001
                log.warning("embedding failed for segment %.2f-%.2f: %s", start, end, exc)
                continue
            if vec.size == 0:
                continue
            if self._dim is None:
                self._dim = vec.size
            elif vec.size != self._dim:
                log.warning("embedding dim mismatch (%d != %d), skipped", vec.size, self._dim)
                continue
            vectors.append(normalize(vec))
            weights.append(dur)
        if not vectors:
            return None, 0.0
        return merge_embeddings(vectors, weights), float(sum(weights))

    def embed_whole(self, file) -> np.ndarray:
        """Embedding of the entire file (used by `enroll` after VAD cropping)."""
        inference = self.models.embedding_inference()
        result = inference(file)
        vec = result[0] if isinstance(result, tuple) else result
        return normalize(np.asarray(vec, dtype=np.float32).ravel())
