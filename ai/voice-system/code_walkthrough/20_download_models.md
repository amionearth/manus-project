# `scripts/download_models.py` (111 lines)

**Purpose:** a one-time script that downloads the three models **and** writes an introspection report of their real API. It exists because the module was written against pyannote 4.2, whose output object and parameter system differ from the older versions most tutorials show — the report (`scripts/download_report.json`) is what the module was written against instead of guesswork.

**Imports and why:** `json` (the report), `os` (the token), `sys`, `time`, `torch`. `pyannote.audio` and `faster_whisper` are imported inside `main()` so the version report can be built even if one of them is broken.

```
19  def get_token() -> str | None:
20      for key in ("HF_TOKEN", "HUGGING_FACE_HUB_TOKEN", "HUGGINGFACE_TOKEN"):
21          v = os.environ.get(key)
22          if v:
23              return v.strip()
24      return None
```

A **copy** of `models.hf_token()` rather than an import, so the script works before the package is importable and cannot be broken by a change in the module. It never prints the token — only whether one was found.

```
28      report: dict = {"versions": {}, "pipeline": {}, "embedding": {}, "whisper": {}}
32      report["versions"] = {"pyannote.audio": ..., "faster_whisper": ..., "torch": torch.__version__}
37      token = get_token()
38      print(f"[download] HF token found: {bool(token)}", flush=True)
39      if not token:
40          print("[download] ERROR: no HF token in environment", flush=True)
41          return 2
```

Lines 38–41: the token is required **before** anything else, because the diarization model is gated. Exit code 2 marks a setup problem rather than a crash. `flush=True` keeps the progress visible when output is redirected to a log.

```
46      t0 = time.time()
47      pipeline = Pipeline.from_pretrained("pyannote/speaker-diarization-community-1", token=token)
50      report["pipeline"]["class"] = type(pipeline).__name__
51      for attr in ("parameters", "default_parameters"):
52          try:
53              val = getattr(pipeline, attr, None)
54              if callable(val): val = val()
56              report["pipeline"][attr] = {k: str(v) for k, v in dict(val or {}).items()}
57          except Exception as exc:
58              report["pipeline"][attr] = f"<error: {exc!r}>"
```

- Line 47: the download itself (about 62 MB plus dependencies).
- Lines 51–58: dumps the pipeline's parameter tree, handling both a method and an attribute and stringifying every value (the values are nested dicts of floats). A failure is recorded **in the report**, not raised — introspection must not stop the download.

```
59      report["pipeline"]["attrs"] = [a for a in dir(pipeline) if not a.startswith("__")]
62      report["pipeline"]["call_signature"] = str(inspect.signature(pipeline.__call__))
63      report["pipeline"]["instantiate_signature"] = str(inspect.signature(pipeline.instantiate))
65      report["pipeline"]["has_speaker_embedding"] = hasattr(pipeline, "_speaker_embedding") or hasattr(pipeline, "speaker_embedding")
66      for attr in ("_speaker_embedding", "speaker_embedding", "_segmentation", "segmentation", "_clustering", "clustering"):
67          obj = getattr(pipeline, attr, None)
68          if obj is not None:
69              report["pipeline"][attr] = f"{type(obj).__name__}"
```

- Lines 62–63: the **call signatures** — this is how `pipeline(audio_dict, **kwargs)` and `pipeline.instantiate({...})` in `models.py` were confirmed rather than guessed.
- Lines 65–69: the sub-model attributes, which answered the key question "does the pipeline expose its own embedding model?" The answer here was no (it is a config dict), which is why `embedding.model` is configured separately.

```
74      t0 = time.time()
77      try:
78          emb_model = Model.from_pretrained("pyannote/wespeaker-voxceleb-resnet34-LM", token=token)
81          report["embedding"]["model"] = "pyannote/wespeaker-voxceleb-resnet34-LM"
82      except Exception as exc:
83          report["embedding"]["wespeaker_error"] = repr(exc)
84          emb_model = Model.from_pretrained("pyannote/embedding", token=token)
86      emb_inference = Inference(emb_model, window="whole", device=torch.device("cpu"))
87      probe = torch.zeros(1, 16000 * 3)
88      vec = emb_inference({"waveform": probe, "sample_rate": 16000})
89      report["embedding"]["dim"] = int(vec.shape[0])
```

- Lines 77–85: the same primary-then-fallback logic as `models.py`, here also recording why the primary failed.
- Lines 87–89: a **3-second probe of silence** to measure the output dimension (256) without needing real audio. That number is what the module's comments and the database `dim` column refer to.

```
94      t0 = time.time()
97      wm = WhisperModel("small", device="cpu", compute_type="int8")
98      del wm
99      report["whisper"] = {"model": "small", "load_s": round(time.time() - t0, 1)}
```

Downloads Whisper small and immediately frees it — the download is the point, the timing is a bonus. `del wm` does not guarantee the memory is returned, but the process exits right after.

```
102     out = os.path.join(os.path.dirname(__file__), "download_report.json")
103     with open(out, "w", encoding="utf-8") as fh:
104         json.dump(report, fh, indent=2)
```

The report next to the script. **Never contains the token**, only `bool(token)`.

**Measured (from `download_report.json`):** pipeline download and load 17.7 s, embedding dim 256, Whisper small loaded in 1.9 s on the second run. **Known failure mode:** without the licence accepted, `from_pretrained` raises `GatedRepoError`/401 and the script exits with a traceback (the download was refused in the first attempt on this machine, before the licence was accepted).
