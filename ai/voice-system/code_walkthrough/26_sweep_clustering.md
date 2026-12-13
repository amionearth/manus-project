# `scripts/sweep_clustering.py` (27 lines)

**Purpose:** a tiny parameter sweep: run diarization on three clips at five clustering thresholds and print how many speakers each combination finds. Used to check whether tuning the threshold could have solved the merge, before deciding to fix it in code.

**Imports:** `os`, `sys` (path), `torch`, and the module's `load_audio`, `Config`, `ModelManager`.

```
13  cfg = Config.load()
14  pipe = ModelManager.get(cfg).pipeline()
15  base = r"C:\Users\LENOVO\Desktop\project\manus\voice-system\tests\audio"
16  clips = {"turns": "turns_test.wav", "convo": "convo_ami_nik.wav", "stranger": "stranger_test.wav"}
17  thresholds = [0.6, 0.7, 0.8, 0.9, 1.0]
```

Three clips — clean two-speaker turns, a natural conversation and the stranger clip — times five thresholds (VBx clustering threshold; higher means fewer, larger clusters).

```
19  for t in thresholds:
20      pipe.instantiate({"clustering": {"threshold": t}})
21      row = []
22      for name, fname in clips.items():
23          audio, sr = load_audio(os.path.join(base, fname))
24          out = pipe({"waveform": torch.from_numpy(audio).unsqueeze(0), "sample_rate": sr})
25          labels = {l for _, _, l in out.speaker_diarization.itertracks(yield_label=True)}
26          row.append(f"{name}={len(labels)}")
27      print(f"threshold {t}: " + "  ".join(row), flush=True)
```

- Line 20: `pipe.instantiate({...})` **rebuilds** the pipeline with the new parameter. Note that the return value is discarded — in pyannote 4.x `instantiate` mutates the pipeline in place, so this works, but the code would silently use the old pipeline if that ever changed. That reliance is exactly why `models.py` captures the return value defensively.
- Lines 24–25: count the distinct speaker labels per clip.
- Line 27: `flush=True` so each line appears immediately even when redirected.

**Output (real):** for every threshold from 0.6 to 1.0 the result was the same — `turns=1 convo=2 stranger=2` (turns_test is the clip that merges). That was the evidence that **no threshold value fixes the clean two-voice clip**: the problem is in the clustering's decision on that audio, not in a threshold that could be tuned. Hence the post-processing approach in `pipeline.py` instead of a magic number in `config.yaml`.

**Cost:** 15 full diarization runs; about four minutes on this CPU. **Read-only.**
