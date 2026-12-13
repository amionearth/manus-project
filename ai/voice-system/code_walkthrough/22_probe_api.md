# `scripts/probe_api.py` (68 lines)

**Purpose:** a throw-away investigation script that answered "what does the installed pyannote 4.2 actually return?" before the module was written against it. It is kept because every design decision in `models.py` and `pipeline.py` traces back to its output.

**Imports:** `os`, `sys` (path), `time`, `numpy`, `torch`, and the module's own `load_audio`, `Config`, `ModelManager`. Line 9 puts the project root on `sys.path` so it can run as `python scripts\probe_api.py`.

```
15  cfg = Config.load()
16  mm = ModelManager.get(cfg)
17  pipe = mm.pipeline()
19  print("pipeline.embedding type:", type(getattr(pipe, "embedding", None)).__name__)
20  emb_attr = getattr(pipe, "embedding", None)
21  for a in ("model", "window", "device", "min_num_samples"):
22      if emb_attr is not None and hasattr(emb_attr, a):
23          print(f"  embedding.{a}:", str(getattr(emb_attr, a))[:120])
```

- Line 17: loads (and downloads) the diarization pipeline through the module's own manager, which also proves the manager works.
- Lines 19–23: inspects `pipe.embedding`. The answer here was that it is a **config dict**, not a model object — the single most important finding, because it meant the module needed its own embedding model (`embedding.model`).

```
25  wav_path = r"C:\Users\LENOVO\...\tests\audio\convo_ami_nik.wav"
26  audio, sr = load_audio(wav_path)
30  out = pipe({"waveform": torch.from_numpy(audio).unsqueeze(0), "sample_rate": sr})
32  print("output attrs:", [a for a in dir(out) if not a.startswith("_")])
33  for name in ("speaker_diarization", "exclusive_speaker_diarization"):
34      ann = getattr(out, name, None)
35      if ann is None: print(f"{name}: MISSING"); continue
38      turns = [(round(s.start, 2), round(s.end, 2), str(l)) for s, _, l in ann.itertracks(yield_label=True)]
```

- Line 30: the **in-memory dict input** format, confirmed here before being used in `pipeline._audio_dict`.
- Lines 32–38: lists the output's attributes and prints the first turns of both annotations. This is where `exclusive_speaker_diarization` was confirmed to exist, which is why `use_exclusive: true` is possible at all.

```
46  inf = mm.embedding_inference()
47  from pyannote.core import Segment
49  file_dict = {"waveform": torch.from_numpy(audio).unsqueeze(0), "sample_rate": sr}
51  res = inf.crop(file_dict, Segment(0.5, 3.5))
52  print(f"crop result type: {type(res).__name__}, took {time.perf_counter()-t0:.2f}s")
53  vec = res[0] if isinstance(res, tuple) else res
55  print("embedding shape:", vec.shape, "dtype:", vec.dtype, "norm:", float(np.linalg.norm(vec)))
57  whole = inf(file_dict)
59  print(f"whole-file embedding shape: {np.asarray(wvec).shape}, took ...")
```

- Line 51: `crop` on a 3-second range — the exact call `embeddings._embed_segment` makes.
- Lines 53–55: confirmed the result is a plain array (not a tuple) with a **norm around 2.4**, which is why the module normalises.
- Lines 57–59: the whole-file call used by `embed_whole`.

```
63  from faster_whisper.vad import VadOptions, get_speech_timestamps
65  segs = get_speech_timestamps(audio, VadOptions(threshold=0.5), sampling_rate=sr)
66  print(f"silero vad: {len(segs)} segments, first={segs[0] if segs else None}")
67  print("PROBE OK")
```

The Silero VAD API, which is what `audio._silero_segments` wraps. `PROBE OK` at the end is the success marker.

**Not part of the module; no side effects** beyond the one-time model download.
