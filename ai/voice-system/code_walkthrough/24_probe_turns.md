# `scripts/probe_turns.py` (47 lines)

**Purpose:** answers two questions at once: (1) *are the two voices separable at all* — measured on **ground-truth turn boundaries**, so diarization errors cannot blur the answer; and (2) *does forcing `num_speakers` help* the pipeline. The results are the evidence behind `diarization.min_speakers` and behind the post-hoc speaker-count correction in `pipeline.py`.

**Imports:** `json`, `os`, `sys` (path), `numpy`, `torch`, `pyannote.core.Segment`, and the module's `load_audio`, `Config`, `normalize`, `ModelManager`.

```
22  base = r"C:\Users\LENOVO\Desktop\project\manus\voice-system\tests\audio"
24  audio, sr = load_audio(os.path.join(base, "turns_test.wav"))
25  d = {"waveform": torch.from_numpy(audio).unsqueeze(0), "sample_rate": sr}
26  gt = json.load(open(os.path.join(base, "ground_truth.json"), encoding="utf-8"))["turns_test.wav"]
```

Line 26: the clip's ground truth, so every measured embedding is from a **single real turn** — the cleanest possible probe of the embedding model.

```
28  vecs = []
29  for g in gt:
30      v = normalize(np.asarray(inf.crop(d, Segment(g["start"], g["end"]))))
31      vecs.append(v)
32      print(f"{g['speaker']:>5} {g['start']:5.2f}-{g['end']:5.2f} ({g['end']-g['start']:.1f}s)")
```

One embedding per true turn via `inf.crop`, normalised — the same operation `embeddings._embed_segment` performs.

```
34  print("\nper-turn cosine matrix")
35  print("      " + " ".join(f"{i:5d}" for i in range(len(vecs))))
36  for i, a in enumerate(vecs):
37      print(f"{i:2d} {gt[i]['speaker'][:3]:>3} " + " ".join(f"{float(np.dot(a, b)):5.2f}" for b in vecs))
```

The full 6×6 matrix with the true speaker name in the row label. With unit vectors the dot product **is** the cosine — that is why `db.normalize` matters.

```
39  same = [... np.dot(vecs[i], vecs[j]) ... if gt[i]["speaker"] == gt[j]["speaker"]]
40  diff = [... if gt[i]["speaker"] != gt[j]["speaker"]]
41  print(f"\nsame-speaker turns: mean={np.mean(same):.3f} max={np.max(same):.3f}")
42  print(f"different-speaker turns: mean={np.mean(diff):.3f} max={np.max(diff):.3f}")
```

The pair of numbers that define the achievable separation. **Measured:** same-speaker mean ≈ 0.78, different-speaker mean ≈ 0.10, max different ≈ 0.27 — a wide, clean gap. This is why `matching.identified_threshold` 0.42 was chosen: it sits in the middle of the gap with margin on both sides.

```
44  for kwargs in ({}, {"num_speakers": 2}, {"min_speakers": 2, "max_speakers": 3}):
45      out = pipe(d, **kwargs)
46      turns = [(round(s.start, 1), round(s.end, 1), l) for s, _, l in out.speaker_diarization.itertracks(yield_label=True)]
47      print(f"\npipeline{kwargs or ' (auto)'}: {len({t[2] for t in turns})} speakers, {len(turns)} turns -> {turns[:8]}")
```

Three runs: automatic, forced exactly two, and a 2–3 range. Line 47 prints the speaker count and the first eight turns for each.

**Result that shaped the design:** on the clean two-voice clip the automatic run produced **1 speaker**, `num_speakers=2` produced 2, and `min_speakers=2, max_speakers=3` also produced 2. That proved the VBx clustering threshold was merging distinct voices on this kind of audio — so the module sets `min_speakers: 2` by default and re-splits merged clusters afterwards using the enrolled voiceprints (`_split_clusters_by_enrollment`).

**Side effects:** none (read-only). **Fragile:** line 22 hard-codes this laptop's path.
