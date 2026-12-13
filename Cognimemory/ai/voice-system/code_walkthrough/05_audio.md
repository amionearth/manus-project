# `voice_labeler/audio.py` (130 lines)

**Purpose:** everything between "a file on disk" and "a 16 kHz mono float32 array with known speech regions": hashing, decoding, resampling, voice activity detection (VAD) and two small measurements.

**Imports and why:**
- `hashlib` — SHA-256 of the file.
- `logging` — a module logger (`voice_labeler.audio`).
- `math` — `math.isfinite` in `is_finite`.
- `subprocess` — calling `ffmpeg` for formats libsndfile cannot read.
- `tempfile` — the temporary `.wav` ffmpeg writes.
- `pathlib.Path`, `numpy`.

`soundfile` and `scipy.signal` are imported **inside functions**, not at the top, so importing this module stays cheap and a missing audio library only fails when audio is actually used.

**Who calls it:** `pipeline.py` (load, VAD, speech seconds), `cli.py` indirectly, `scripts/probe_*.py`, `tests/run_eval.py` indirectly.

```
19  TARGET_SR = 16_000
```

Both pyannote and faster-whisper want 16 kHz mono; doing the conversion once here means no later stage has to think about sample rates.

## `sha256_file(path)` (lines 22–27)

```
22  def sha256_file(path: str | Path) -> str:
23      h = hashlib.sha256()
24      with open(path, "rb") as fh:
25          for chunk in iter(lambda: fh.read(1 << 20), b""):
26              h.update(chunk)
27      return h.hexdigest()
```

Reads the file in 1 MB chunks instead of loading it, so hashing a large audio file costs almost no memory. `iter(callable, sentinel)` loops until `read` returns `b""`. The digest ends up in `source.sha256`, which lets the integrator detect the same file processed twice. **Measured:** the 40 s file hashed in a fraction of the 1.9 s load stage.

## `_decode_with_ffmpeg(path)` (lines 30–45)

```
30  def _decode_with_ffmpeg(path: Path) -> tuple[np.ndarray, int]:
32      with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
33          tmp_path = tmp.name
34      try:
35          subprocess.run(
36              ["ffmpeg", "-y", "-v", "error", "-i", str(path), "-ac", "1", "-ar", str(TARGET_SR), tmp_path],
37              check=True, capture_output=True,
38          )
40          import soundfile as sf
42          data, sr = sf.read(tmp_path, dtype="float32", always_2d=False)
43          return np.asarray(data), int(sr)
44      finally:
45          Path(tmp_path).unlink(missing_ok=True)
```

- Lines 32–33: Windows cannot reopen a file that `NamedTemporaryFile` still holds open, so the handle is closed (`delete=False`) and the name reused.
- Line 36: `-ac 1` mixes to mono, `-ar 16000` resamples, `-y` overwrites, `-v error` keeps ffmpeg quiet. ffmpeg does the decoding *and* the conversion in one step.
- Line 37: `check=True` raises `CalledProcessError` if ffmpeg fails (for example the file is not audio at all) — that exception propagates out of `load_audio` and becomes `StageError("load")` in the pipeline.
- Lines 44–45: the temporary file is removed **even if something raised**.

**Not handled:** a machine without ffmpeg gets `FileNotFoundError` from `subprocess`, which is also turned into a load error. There is no check for ffmpeg's presence up front.

## `_resample(audio, sr, target)` (lines 48–56)

```
48  def _resample(audio: np.ndarray, sr: int, target: int = TARGET_SR) -> np.ndarray:
49      if sr == target:
50          return audio.astype(np.float32, copy=False)
51      from math import gcd
53      from scipy.signal import resample_poly
55      g = gcd(sr, target)
56      return resample_poly(audio, target // g, sr // g).astype(np.float32)
```

- Lines 49–50: the common case (already 16 kHz) is free and does not even copy.
- Line 55: reduces the ratio, so 44 100 → 16 000 becomes up 160 / down 441 instead of the raw numbers.
- Line 56: polyphase resampling, which is both fast and high quality; the result is cast back to float32 because `resample_poly` returns float64.

## `load_audio(path, target_sr)` (lines 59–76)

```
59  def load_audio(path: str | Path, target_sr: int = TARGET_SR) -> tuple[np.ndarray, int]:
61      path = Path(path)
62      if not path.exists():
63          raise FileNotFoundError(f"audio file not found: {path}")
64      try:
65          import soundfile as sf
67          data, sr = sf.read(str(path), dtype="float32", always_2d=False)
68          if getattr(data, "ndim", 1) > 1:
69              data = data.mean(axis=1)
70          return _resample(np.asarray(data, dtype=np.float32), int(sr), target_sr), target_sr
71      except Exception as exc:  # noqa: BLE001 - libsndfile raises many types
72          log.debug("soundfile failed for %s (%s); trying ffmpeg", path, exc)
73          data, sr = _decode_with_ffmpeg(path)
74          if data.ndim > 1:
75              data = data.mean(axis=1)
76          return _resample(np.asarray(data, dtype=np.float32), int(sr), target_sr), target_sr
```

- Lines 62–63: a clear message before any library is involved.
- Line 67: always float32; `always_2d=False` keeps mono files 1-D.
- Line 68–69: stereo or multi-channel is averaged to mono — a simple downmix, which is fine for speech.
- Lines 71–76: **any** exception from soundfile triggers the ffmpeg path. That deliberately includes "file not found" style errors from libsndfile for formats it does not know. The `# noqa: BLE001` comment marks that the broad catch is intentional: libsndfile raises `LibsndfileError`, `RuntimeError` and `ValueError` depending on the problem.

The return is `(waveform, TARGET_SR)` — always the target rate, which is why the second element is `target_sr` and not the file's own rate. Callers that need the original rate do not exist.

## VAD

### `_silero_segments(audio, sr, vad_cfg)` (lines 80–96)

```
80  def _silero_segments(audio, sr, vad_cfg) -> list[dict] | None:
82      try:
83          from faster_whisper.vad import VadOptions, get_speech_timestamps
85          options = VadOptions(
86              threshold=float(vad_cfg["threshold"]),
87              min_speech_duration_ms=int(vad_cfg["min_speech_duration_ms"]),
88              min_silence_duration_ms=int(vad_cfg["min_silence_duration_ms"]),
89              max_speech_duration_s=float(vad_cfg["max_speech_duration_s"]),
90              speech_pad_ms=int(vad_cfg["speech_pad_ms"]),
91          )
92          raw = get_speech_timestamps(audio, options, sampling_rate=sr)
93          return [{"start": r["start"] / sr, "end": r["end"] / sr} for r in raw]
94      except Exception as exc:  # noqa: BLE001
95          log.warning("Silero VAD unavailable (%s); falling back to energy VAD", exc)
96          return None
```

- Lines 85–91: the five `vad.*` settings, passed straight through. `max_speech_duration_s` makes Silero cut a long monologue into ≤ 20 s pieces, which is fine here because the pipeline only needs *whether* there is speech, not its segmentation.
- Line 92: the ONNX model that ships inside faster-whisper, so no extra download.
- Line 93: converts **sample indices to seconds**, which is the unit used everywhere else in the module.
- Lines 94–96: any failure (missing onnxruntime, a corrupted model) returns `None` — the signal to the caller to use the fallback. **This path was never exercised in testing** (Silero is installed here), marked NOT RUN in MODULE_DOCS section 11.7.

### `_energy_segments(audio, sr, vad_cfg)` (lines 99–123)

```
99  def _energy_segments(audio, sr, vad_cfg) -> list[dict]:
101     frame = int(0.03 * sr)
102     n = len(audio) // frame
103     if n == 0:
104         return []
105     rms = np.sqrt(np.mean(audio[: n * frame].reshape(n, frame) ** 2, axis=1) + 1e-12)
106     db = 20 * np.log10(rms + 1e-12)
107     floor = float(np.percentile(db, 10))
108     threshold = max(floor + 8.0, -55.0)
109     active = db > threshold
```

- Line 101: 30 ms frames — a standard speech-analysis window.
- Lines 102–104: a file shorter than one frame has no speech by definition.
- Lines 105–106: RMS energy per frame in decibels; the `1e-12` avoids `log(0)`.
- Line 107: the 10th percentile is taken as the noise floor, so the threshold adapts to a quiet or a noisy room.
- Line 108: speech must be at least 8 dB above that floor, and never below −55 dBFS.
- Line 109: a boolean per frame.

```
110     segments: list[dict] = []
111     start = None
112     for i, flag in enumerate(active):
113         t = i * frame / sr
114         if flag and start is None:
115             start = t
116         elif not flag and start is not None:
117             segments.append({"start": start, "end": t})
118             start = None
119     if start is not None:
120         segments.append({"start": start, "end": len(audio) / sr})
122     min_len = vad_cfg["min_speech_duration_ms"] / 1000.0
123     return [s for s in segments if s["end"] - s["start"] >= min_len]
```

A simple state machine: start a segment on the first active frame, close it on the first silent frame, close an open segment at the end of the file, then drop segments shorter than `min_speech_duration_ms`. It does **not** use `min_silence_duration_ms`, so it produces many short fragments compared with Silero — acceptable for a fallback that only decides "is there speech".

### `detect_speech(audio, sr, vad_cfg)` (lines 126–130)

```
126 def detect_speech(audio, sr, vad_cfg) -> list[dict]:
127     segments = _silero_segments(audio, sr, vad_cfg)
128     if segments is None:
129         segments = _energy_segments(audio, sr, vad_cfg)
130     return segments
```

Three lines, but they define the contract: **always returns a list** (never `None`), so callers do not need a null check.

## Measurements

```
133 def total_speech_s(segments) -> float:
137     ordered = sorted((s["start"], s["end"]) for s in segments)
138     total, cur_s, cur_e = 0.0, ordered[0][0], ordered[0][1]
139     for s, e in ordered[1:]:
140         if s <= cur_e:
141             cur_e = max(cur_e, e)
142         else:
143             total += cur_e - cur_s
144             cur_s, cur_e = s, e
145     total += cur_e - cur_s
146     return total
```

The **union** of the segments, not their sum: overlapping or touching segments are merged before measuring. This matters because Silero's segments can overlap when `speech_pad_ms` is used, and because `_match_speakers` feeds it both VAD segments and diarization turns. An empty list returns `0.0` (line 135, not shown above).

```
149 def audio_duration_s(path) -> float:
152     try:
153         info = sf.info(str(path))
154         return float(info.frames) / float(info.samplerate)
155     except Exception:
156         audio, sr = load_audio(path)
157         return len(audio) / sr
```

Reads only the header when possible (fast, no decoding) and falls back to a full decode for formats soundfile cannot inspect. **Not called by the pipeline** — `process_audio` divides `len(audio) / sr` itself — it is a convenience for scripts and integrators.

```
160 def is_finite(x: float) -> bool:
161     return isinstance(x, (int, float)) and math.isfinite(x)
```

A guard against `nan`/`inf` leaking into JSON. **Dead code:** nothing calls it (issue I-10 in MODULE_DOCS).

**Summary:** reads audio files (and writes one temporary file inside `_decode_with_ffmpeg`); no network, no database, no global state. Exceptions: `FileNotFoundError`, `CalledProcessError` from ffmpeg, and whatever soundfile raises on a corrupt file.
