# `voice_labeler/embeddings.py` (70 lines)

**Purpose:** turn the diarizer's turns into **one voiceprint per speaker** — the spec's rule "combine all segments of one speaker in the file into one embedding". It also embeds a whole enrolment clip in one call.

**Imports and why:**
- `logging` — warnings when a segment fails.
- `numpy` — the arrays.
- `.db.merge_embeddings, normalize` — the shared vector maths (so normalisation is identical everywhere).

`pyannote.core.Segment` is imported inside `_embed_segment`, keeping the module import light.

**Who calls it:** `pipeline.py:88` creates a `SpeakerEmbedder`; `pipeline.enroll` calls `embed_whole` (line 138); `pipeline._match_speakers` calls `embed_speaker` (line 291); `pipeline._estimate_speaker_count` calls the private `_embed_segment` (line 367 — issue I-4).

## `turn_overlaps(turn, others, min_overlap_s)` (lines 20–26)

```
20  def turn_overlaps(turn, others, min_overlap_s) -> bool:
21      s, e = turn
22      for os_, oe in others:
23          overlap = min(e, oe) - max(s, os_)
24          if overlap >= min_overlap_s:
25              return True
26      return False
```

The standard interval-overlap formula: the overlap of `[s, e]` and `[os_, oe]` is `min(ends) − max(starts)`, and it is negative when they do not touch. Returns as soon as one overlap reaches the minimum. `min_overlap_s` exists so that a few milliseconds of diarizer jitter do not disqualify a segment.

## `class SpeakerEmbedder` (lines 29–84)

```
29  class SpeakerEmbedder:
30      def __init__(self, cfg, models):
31          self.cfg = cfg
32          self.models = models
33          self._dim: int | None = None
```

- Line 32: the `ModelManager` is injected rather than created, so the models are shared with the rest of the process.
- Line 33: remembers the embedding dimension after the first segment, so a mixed-model situation is detected (lines 68–72).

### `_embed_segment(file, start, end)` (lines 35–43)

```
35      def _embed_segment(self, file, start: float, end: float) -> np.ndarray:
36          from pyannote.core import Segment
38          inference = self.models.embedding_inference()
39          result = inference.crop(file, Segment(start, end))
41          vec = result[0] if isinstance(result, tuple) else result
42          arr = np.asarray(vec, dtype=np.float32).ravel()
43          return arr
```

- Line 39: `crop` asks pyannote for exactly that time range of the in-memory waveform — no audio is written to disk.
- Line 41: pyannote versions differ; some return `(embedding, duration)`, others just the embedding. This one line absorbs both, and `scripts/probe_api.py:51-55` confirmed the installed version returns a plain array with a norm around 2.4.
- Line 42: flattened float32, **not** normalised here — normalisation happens where the vector is used (line 73), so a caller can still see the raw norm.

### `embed_speaker(file, segments, all_segments)` (lines 45–77)

```
45      def embed_speaker(self, file, segments, all_segments) -> tuple[np.ndarray | None, float]:
50          min_len = float(self.cfg.get("embedding.min_segment_s", 0.25))
51          overlap_min = float(self.cfg.get("utterances.overlap_min_s", 0.3))
52          vectors: list[np.ndarray] = []
53          weights: list[float] = []
54          for start, end in segments:
55              dur = end - start
56              if dur < min_len:
57                  continue
58              others = [(s, e) for (s, e) in all_segments if not (abs(s - start) < 1e-6 and abs(e - end) < 1e-6)]
59              if turn_overlaps((start, end), others, overlap_min):
60                  continue
```

- Line 56: segments shorter than 0.25 s give meaningless voiceprints, so they are skipped.
- Line 58: "everyone except me" — the current segment is removed from the comparison list by exact time equality (hence the `1e-6` tolerance for float comparison). **Fragile:** if the same speaker has two turns with *identical* start and end times (impossible in practice), both would be excluded.
- Lines 59–60: **segments where someone else is also talking are skipped entirely**, because mixed speech would pollute the voiceprint. This is why `total_speech_s` in the output can be smaller than the diarizer's total.

```
61              try:
62                  vec = self._embed_segment(file, start, end)
63              except Exception as exc:  # noqa: BLE001
64                  log.warning("embedding failed for segment %.2f-%.2f: %s", start, end, exc)
65                  continue
66              if vec.size == 0:
67                  continue
68              if self._dim is None:
69                  self._dim = vec.size
70              elif vec.size != self._dim:
71                  log.warning("embedding dim mismatch (%d != %d), skipped", vec.size, self._dim)
72                  continue
73              vectors.append(normalize(vec))
74              weights.append(dur)
75          if not vectors:
76              return None, 0.0
77          return merge_embeddings(vectors, weights), float(sum(weights))
```

- Lines 61–65: one bad segment does not abort the speaker; it is logged and skipped.
- Lines 66–72: dimension consistency. The check is per `SpeakerEmbedder` instance, not against the database — a mismatch with *stored* prints is caught later in `matcher._scores`.
- Lines 73–74: each vector is normalised and weighted by its duration, so longer segments count more.
- Lines 75–76: **no usable segment** → `(None, 0.0)`. The matcher turns a `None` embedding into an "unknown" speaker with score 0.0 (`matcher.py:77-78`).
- Line 77: the duration-weighted average (MODULE_DOCS section 8.5) and the number of seconds actually used.

**Measured:** on the 40 s local-TTS file the whole matching stage, including these embeddings, took 2.1–4.5 s.

### `embed_whole(file)` (lines 79–84)

```
79      def embed_whole(self, file) -> np.ndarray:
81          inference = self.models.embedding_inference()
82          result = inference(file)
83          vec = result[0] if isinstance(result, tuple) else result
84          return normalize(np.asarray(vec, dtype=np.float32).ravel())
```

Embeds the entire array in one call and normalises. Used only by `enroll`, and the caller has already cropped the clip to its speech regions (`pipeline._crop_to_speech`), so silence does not dilute the voiceprint.

**Edge cases handled:** no segments, zero-length segments, an embedding failure on one segment, a dimension change mid-file.
**Edge cases not handled:** an embedding that contains `nan` (it would poison the centroid — never observed), and a `file` that is not the pyannote dict format (would raise from pyannote, caught by the per-segment `try`).
**What it writes:** nothing. **Exceptions:** only what pyannote raises outside the per-segment `try` (that is, from `embedding_inference()` itself on the first call).
