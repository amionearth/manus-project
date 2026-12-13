# `scripts/probe_diarization.py` (34 lines)

**Purpose:** looks inside the diarization pipeline stage by stage on a clip where it was known to fail (the two-speaker clip reported as one speaker). Used to find out **where** the merge happens — segmentation, embeddings or clustering — instead of guessing.

**Imports:** `os`, `sys` (path), `torch`, and the module's `load_audio`, `Config`, `ModelManager`.

```
13  cfg = Config.load()
14  pipe = ModelManager.get(cfg).pipeline()
15  print("instantiated:", pipe.instantiated)
16  print("current params:", {k: str(v)[:60] for k, v in (pipe.parameters() if callable(pipe.parameters) else {}).items()})
```

- Line 15: `pipe.instantiated` tells whether the pipeline has been rebuilt with custom parameters — a detail that matters because `instantiate()` returns a **new** object in some pyannote versions rather than modifying in place.
- Line 16: prints the current parameter tree, truncated to 60 characters per value so nested dicts stay readable.

```
18  base = r"C:\Users\LENOVO\Desktop\project\manus\voice-system\tests\audio"
19  for fname in ("turns_test.wav", "convo_ami_nik.wav"):
20      audio, sr = load_audio(os.path.join(base, fname))
21      d = {"waveform": torch.from_numpy(audio).unsqueeze(0), "sample_rate": sr}
23      seg = pipe.get_segmentations(d)
24      if isinstance(seg, dict):
25          for k, v in seg.items():
26              n = len(list(v.itertracks(yield_label=True))) if hasattr(v, "itertracks") else "?"
27              print(f"  segmentation[{k}]: {n} tracks")
30      emb = pipe.get_embeddings(d, seg)
31      print("  embeddings:", type(emb).__name__, getattr(emb, "shape", None))
32      out = pipe(d)
33      print("  final speakers:", sorted({l for _, _, l in out.speaker_diarization.itertracks(yield_label=True)}))
```

- Line 23: runs only the **segmentation** stage — this shows whether the problem starts there.
- Lines 24–28: the stage returns either a dict of annotations or one annotation, depending on the pipeline version, so both are handled.
- Line 30: runs the **embedding** stage on the segmentation.
- Line 32–33: the full pipeline, for comparison. If the segmentation already had one cluster, the problem is earlier than clustering; if it had several and the final output merged them, the clustering threshold is the suspect.

**Conclusion this script supported:** the segmentation produced multiple tracks and the merge happened at the clustering step, which is why `scripts/sweep_clustering.py` swept the clustering threshold next, and why the module ended up correcting the speaker count *after* the pipeline instead of trying to tune the threshold.

**Side effects:** none beyond loading the models.
