# `scripts/diag_embeddings.py` (75 lines)

**Purpose:** the script that diagnosed the real bug behind "everything is ami". It compares an **enrolment clip** with each **diarized speaker** of a test file and prints a full similarity matrix, plus a per-segment breakdown. This is where the difference between "embedding the whole clip" and "embedding per segment" was found.

**Imports:** `os`, `sys` (path), `numpy`, `torch`, `pyannote.core.Segment`, and the module's `detect_speech`, `load_audio`, `total_speech_s` (imported but unused), `Config`, `normalize`, `ModelManager`.

## `emb_file(path)` (lines 23–29)

```
23  def emb_file(path):
24      audio, sr = load_audio(path)
25      segs = detect_speech(audio, sr, cfg.data["vad"])
26      pieces = [audio[int(s["start"] * sr): int(s["end"] * sr)] for s in segs]
27      clean = np.concatenate(pieces)
28      d = {"waveform": torch.from_numpy(clean).unsqueeze(0), "sample_rate": sr}
29      return normalize(np.asarray(inf(d)))
```

- Lines 25–27: the speech segments are cut out and **joined into one array with the silences removed**, then embedded as a single "whole" call. This is exactly what `enroll` does (`embeddings.embed_whole` after `detect_speech`).
- This is the **enrolment side** of the comparison, so the enrolment method itself is validated here too.

## `emb_segments(path, segments)` (lines 32–40)

```
32  def emb_segments(path, segments):
33      audio, sr = load_audio(path)
34      d = {"waveform": torch.from_numpy(audio).unsqueeze(0), "sample_rate": sr}
35      vecs, ws = [], []
36      for s, e in segments:
37          v = normalize(np.asarray(inf.crop(d, Segment(s, e))))
38          vecs.append(v)
39          ws.append(e - s)
40      return normalize(np.average(np.stack(vecs), axis=0, weights=ws))
```

The **processing side**: one embedding per diarized segment, then a **duration-weighted average**, normalised again. This mirrors `embeddings.average_embeddings`.

## The comparison (lines 43–63)

```
43  enroll = {
44      "ami": emb_file(os.path.join(base, "enroll_ami.wav")),
45      "nik": emb_file(os.path.join(base, "enroll_nik.wav")),
46      "stranger": emb_file(os.path.join(base, "stranger.wav")),
47  }
49  convo = os.path.join(base, "convo_ami_nik.wav")
51  spk = {
52      "SPK00": [(1.23, 4.79), (9.63, 13.08), (15.22, 16.5), (17.4, 22.9)],
53      "SPK01": [(5.45, 9.38), (13.68, 14.48), (23.5, 28.3)],
54  }
55  infile = {k: emb_segments(convo, v) for k, v in spk.items()}
```

- Lines 51–54: the diarization turns **pasted in by hand** from the probe output. That is a deliberate simplification (the probe script is not run as a library) and a hard-coded dependency on that particular file — this script cannot be re-run meaningfully after the audio changes.
- Line 55: one embedding per diarized speaker, so the matrix compares enrolment vectors against speaker vectors.

```
57  names = list(enroll) + list(infile)
59  print("\nCosine similarity matrix")
60  print("           " + "".join(f"{n:>10}" for n in names))
61  for a in names:
62      row = "".join(f"{float(np.dot(vecs[a], vecs[b])):10.3f}" for b in names)
63      print(f"{a:<10} {row}")
```

A five-by-five matrix of unit-vector dot products: three enrolment clips and two diarized speakers.

## Per-segment breakdown (lines 65–74)

```
66  audio, sr = load_audio(convo)
67  d = {"waveform": torch.from_numpy(audio).unsqueeze(0), "sample_rate": sr}
68  for label, segs in spk.items():
69      for s, e in segs:
70          v = normalize(np.asarray(inf.crop(d, Segment(s, e))))
71          print(f"  {label} {s:6.2f}-{e:6.2f}: ami={...} nik={...} str={...}")
```

Every individual segment against all three enrolment voices. This is the part that exposed the bug: segments labelled `SPK00` were sometimes clearly closer to nik (0.7+) than to ami — proving the **diarization label was wrong for those segments**, not the embeddings.

**Findings that shaped the module:**

1. On this audio, the diarization merged the two voices into one cluster, and its label boundaries drifted across the real turns. The fix was the enrollment-guided re-split in `pipeline._split_clusters_by_enrollment`, plus a default `min_speakers: 2`.
2. A **merged** speaker vector (weighted average over several segments) blurs towards the dominant voice; embedding **per segment** and averaging the *scores* is more robust. That is why `matcher.score_speaker` averages per-segment scores, not just the vectors.

**Fragile:** hard-coded paths and hard-coded `spk` turn lists; **read-only** otherwise.
