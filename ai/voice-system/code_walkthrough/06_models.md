# `voice_labeler/models.py` (137 lines)

**Purpose:** owns the three heavy models — the diarization pipeline, the speaker-embedding model and Whisper — creating each one lazily on first use and keeping it for the life of the process. Also finds the Hugging Face token.

**Imports and why:**
- `logging`, `os`, `threading`, `time` — logging, environment variables, the lock, timing.
- `typing.Any` — the config object is passed in without importing `Config`, which avoids a circular import.

`torch`, `pyannote.audio` and `faster_whisper` are imported **inside** the methods, so importing this module (and therefore `voice_labeler`) costs nothing. That is why the 14 unit tests run in about a second without loading a single model.

**Who calls it:** `pipeline.py:87` (`ModelManager.get(self.cfg)`), and through the pipeline: `pipeline.preload`, `pipeline._diarize`, `pipeline._match_speakers` (via the embedder), `pipeline.process_audio` (via `transcribe`).

## `hf_token()` (lines 19–24)

```
19  def hf_token() -> str | None:
20      for key in ("HF_TOKEN", "HUGGING_FACE_HUB_TOKEN", "HUGGINGFACE_TOKEN"):
21          value = os.environ.get(key)
22          if value and value.strip():
23              return value.strip()
24      return None
```

Checks three environment variable names in order and returns the first non-blank one, or `None`. `.strip()` removes the trailing newline that Windows users often copy along with the token — a real failure mode with `setx`.

The token is **never written to a file and never logged**; it is passed to `from_pretrained(token=...)` and then dropped. The same function is duplicated in `scripts/download_models.py:19-24` (a copy, not an import, so the script works before the package is importable).

## `class ModelManager` (lines 27–158)

### The singleton (lines 30–47)

```
30      _instance: "ModelManager | None" = None
31      _instance_lock = threading.Lock()
32
33      def __init__(self, cfg: Any):
34          self.cfg = cfg
35          self._lock = threading.RLock()
36          self._pipeline = None
37          self._embedding = None
38          self._whisper = None
39          self.embedding_model_name: str | None = None
40          self.load_times: dict[str, float] = {}
42      @classmethod
43      def get(cls, cfg: Any) -> "ModelManager":
44          with cls._instance_lock:
45              if cls._instance is None:
46                  cls._instance = cls(cfg)
47              return cls._instance
```

- Lines 30–31: class-level state — one instance per **process**, guarded by a class-level lock so two threads cannot both create it.
- Lines 36–38: `None` means "not loaded yet"; that is the lazy part.
- Line 39: remembers which embedding model actually loaded, because the fallback may be used.
- Line 40: seconds per model, exposed through `preload()`.
- Lines 43–47: double-checked creation. **Important side effect:** the *first* `cfg` passed wins forever. In one process, two `VoiceLabeler` objects with different configs share the models of the first one — fine for model *names*, surprising if a caller expects `stt.model` to change at run time (it will not).

### `pipeline()` — the diarizer (lines 50–84)

```
50      def pipeline(self):
51          with self._lock:
52              if self._pipeline is None:
53                  t0 = time.perf_counter()
54                  from pyannote.audio import Pipeline
56                  name = self.cfg.get("diarization.model")
57                  token = hf_token()
58                  kwargs: dict[str, Any] = {}
59                  if token:
60                      kwargs["token"] = token
61                  log.info("loading diarization pipeline %s", name)
62                  pipe = Pipeline.from_pretrained(name, **kwargs)
```

- Line 51: the re-entrant lock means a second thread waits rather than loading a second copy (which would double the RAM).
- Line 54: pyannote is imported here, at first use.
- Lines 58–60: the token is only passed when it exists, so an already-cached model works with no token at all.

```
64                  overrides: dict[str, dict] = {}
65                  if self.cfg.get("diarization.clustering_threshold") is not None:
66                      overrides.setdefault("clustering", {})["threshold"] = float(...)
69                  if self.cfg.get("diarization.min_duration_off") is not None:
70                      overrides.setdefault("segmentation", {})["min_duration_off"] = float(...)
73                  if overrides:
75                      pipe.instantiate(overrides)
```

- Lines 65–72: the two optional overrides. `None` in the config means "leave pyannote's own default alone" — that is why the check is `is not None` and not a truthiness test (0.0 is a legal threshold).
- Line 75: `instantiate()` applies them. This API was verified with `scripts/probe_api.py` before being used, because pyannote's parameter system changed between versions.

```
76                  device = self.cfg.get("diarization.device", "cpu")
77                  if device != "cpu":
78                      import torch
80                      pipe.to(torch.device(device))
81                  self._pipeline = pipe
82                  self.load_times["diarization"] = time.perf_counter() - t0
83                  log.info("diarization pipeline ready in %.1fs", ...)
84              return self._pipeline
```

- Lines 76–80: torch is only imported when a non-CPU device is requested. On this laptop `device: cpu`, so this branch never runs (**NOT RUN** for CUDA).
- Lines 81–83: cache and record. **Measured load time: 18.5–21.1 s cold, in-process.**

**Exceptions:** `Pipeline.from_pretrained` raises on a missing licence/token (401/403), no network with an empty cache, or a disk error. None of these are caught here — they surface as `StageError("diarization", ...)` in the pipeline, which is what the failure guide keys on.

### `embedding_inference()` — the voiceprint model (lines 87–116)

```
87      def embedding_inference(self):
88          with self._lock:
89              if self._embedding is None:
90                  import torch
91                  from pyannote.audio import Inference, Model
93                  t0 = time.perf_counter()
94                  token = hf_token()
95                  primary = self.cfg.get("embedding.model")
96                  fallback = self.cfg.get("embedding.fallback_model", "pyannote/embedding")
97                  model = None
98                  for name in (primary, fallback):
99                      try:
100                         log.info("loading speaker-embedding model %s", name)
101                         model = Model.from_pretrained(name, token=token) if token else Model.from_pretrained(name)
102                         self.embedding_model_name = name
103                         break
104                     except Exception as exc:  # noqa: BLE001
105                         log.warning("embedding model %s failed to load: %s", name, exc)
106                 if model is None:
107                     raise RuntimeError("no speaker-embedding model could be loaded")
```

- Lines 98–105: try the configured model, then the fallback, logging each failure. The broad catch is intentional: the failure could be a network error, a missing file or an incompatible checkpoint.
- Line 102: records **which** model won, so the `enroll` result can report it (real output: `"embedding_model": "pyannote/wespeaker-voxceleb-resnet34-LM"`).
- Lines 106–107: both failing is a hard error, with a message the failure guide quotes.

```
108                 device = torch.device(self.cfg.get("embedding.device", "cpu"))
109                 self._embedding = Inference(model, window="whole", device=device)
110                 self.load_times["embedding"] = time.perf_counter() - t0
```

- Line 109: `window="whole"` makes pyannote average over the **entire** crop instead of sliding a window — exactly what we want for a segment-level voiceprint.

**Known risk (issue I-11):** if the fallback model has a different output dimension, stored voiceprints become incompatible and every match is skipped with a warning (`matcher.py:54-56`). Nothing checks for that.

**Measured load time: 0.7–1.3 s.**

### `whisper()` (lines 119–137)

```
119     def whisper(self):
120         with self._lock:
121             if self._whisper is None:
122                 from faster_whisper import WhisperModel
124                 t0 = time.perf_counter()
125                 name = self.cfg.get("stt.model")
127                 kwargs: dict[str, Any] = {
128                     "device": self.cfg.get("stt.device", "cpu"),
129                     "compute_type": self.cfg.get("stt.compute_type", "int8"),
130                 }
131                 download_root = self.cfg.get("stt.download_root")
132                 if download_root:
133                     kwargs["download_root"] = download_root
134                 self._whisper = WhisperModel(name, **kwargs)
135                 self.load_times["whisper"] = time.perf_counter() - t0
137             return self._whisper
```

`WhisperModel("small", device="cpu", compute_type="int8")` — the int8 quantisation is what makes Whisper usable on this CPU. `download_root` is optional (only passed when set), which lets a deployment keep the 0.9 GB of model files on another disk. **Measured load time: 2.1–2.9 s.**

### `preload()` (lines 139–143)

```
139     def preload(self) -> dict[str, float]:
140         self.pipeline()
141         self.embedding_inference()
142         self.whisper()
143         return dict(self.load_times)
```

Loads all three in a fixed order and returns a copy of the timings. Used by `run_eval.py:141` (real output: `{'diarization': 17.7, 'embedding': 0.5, 'whisper': 1.9}` on a warm cache) and available as `python -m voice_labeler preload`.

### `release()` (lines 145–158)

```
145     def release(self) -> None:
146         with self._lock:
147             self._pipeline = None
148             self._embedding = None
149             self._whisper = None
151             try:
152                 import gc
153                 import torch
155                 gc.collect()
156                 torch.cuda.empty_cache() if torch.cuda.is_available() else None
157             except Exception:
158                 pass
```

Drops the references and asks Python to collect, so ~2.3 GB can be reclaimed. Line 156 is a conditional expression used as a statement — legal but odd, and pointless on a CPU-only machine. **Dead code: nothing calls it** (issue I-10). The `except: pass` hides any error during collection.

**Summary of side effects:** downloads model files into the Hugging Face cache on first use, allocates several GB of RAM, reads five environment variables (three token names). **Global state:** the singleton instance and the cached models. **No files are written** by this module other than what the libraries cache.
