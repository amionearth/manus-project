# `tests/make_test_audio.py` (110 lines)

**Purpose:** builds the six evaluation clips **with exact ground-truth timings**. Each dialogue turn was synthesised as its own file first, so when a turn is placed into a clip its start and end are known to the sample — the evaluation compares the module against that, not against the module's own diarization.

**Imports and why:** `json` (writing `ground_truth.json`), `Path`, `numpy` (assembling and mixing), `soundfile` (reading and writing WAVs). `scipy.signal.resample_poly` is imported inside `load()` because it is only needed for a non-16 kHz input.

**Who calls it:** a human, once, before `run_eval.py`. It writes into `tests/audio/`.

```
24  SR = 16_000
25  AUDIO = Path(__file__).resolve().parent / "audio"
26  TURNS = AUDIO / "turns"
27  GAP = 0.8
28  LEAD = 0.4
```

- Line 24: 16 kHz, matching what the module uses internally.
- Line 27: **0.8 s of silence between turns** — larger than `utterances.max_gap_s` (0.6), so each turn must come out as separate sentences.
- Line 28: 0.4 s of silence at the start, so a turn does not begin at time 0 (a small realism detail).

## `load(path)` (lines 31–42)

```
31  def load(path: Path) -> np.ndarray:
32      data, sr = sf.read(str(path), dtype="float32", always_2d=False)
33      if data.ndim > 1:
34          data = data.mean(axis=1)
35      if sr != SR:
38          g = gcd(sr, SR)
41          data = resample_poly(data, SR // g, sr // g).astype(np.float32)
42      return np.asarray(data, dtype=np.float32)
```

Reads a turn, mixes to mono, resamples to 16 kHz with the same gcd trick as `audio._resample`. The turn files came from a TTS service at 24 kHz, so line 35's branch is the one that runs.

## `silence(seconds)` (lines 45–46)

```
45  def silence(seconds: float) -> np.ndarray:
46      return np.zeros(int(seconds * SR), dtype=np.float32)
```

Digital silence, which is what makes the "gap" boundaries exact.

## `assemble(items)` (lines 49–60)

```
49  def assemble(items: list[tuple[str, str]]) -> tuple[np.ndarray, list[dict]]:
51      parts: list[np.ndarray] = [silence(LEAD)]
52      t = LEAD
53      truth: list[dict] = []
54      for speaker, clip in items:
55          audio = load(TURNS / f"{clip}.wav") if (TURNS / f"{clip}.wav").exists() else load(AUDIO / f"{clip}.wav")
56          parts.append(audio)
57          truth.append({"start": round(t, 3), "end": round(t + len(audio) / SR, 3), "speaker": speaker})
58          parts.append(silence(GAP))
59          t += len(audio) / SR + GAP
60      return np.concatenate(parts), truth
```

- Line 51–52: the running clock `t` starts after the lead-in silence.
- Line 55: a turn can come from `turns\` or straight from `audio\` (the stranger clip lives there), so both layouts work.
- Line 57: the ground truth is written **as the audio is placed**, using the same `t` — so the truth can never drift from the audio.
- Line 59: advance by the clip length plus the gap. Every subsequent turn's timings are therefore exact.

## `save(path, audio)` (lines 63–65)

```
63  def save(path: Path, audio: np.ndarray) -> None:
64      sf.write(str(path), audio, SR, subtype="PCM_16")
65      print(f"wrote {path.name}: {len(audio) / SR:.2f}s")
```

16-bit PCM, which is what a phone recording would be; the printed duration is the cross-check that appears in MODULE_DOCS section 11.4.

## `main()` — the six clips (lines 68–109)

```
71      dialogue = [("ami", "ami_1"), ("nik", "nik_1"), ("ami", "ami_2"),
72                  ("nik", "nik_2"), ("ami", "ami_3"), ("nik", "nik_3")]
73      turns, truth["turns_test.wav"] = assemble(dialogue)
74      save(AUDIO / "turns_test.wav", turns)
```

**turns_test.wav** — the baseline: six alternating turns, both people enrolled.

```
76      stranger, truth["stranger_test.wav"] = assemble([("ami", "ami_1"), ("stranger", "stranger"), ("nik", "nik_1")])
77      save(AUDIO / "stranger_test.wav", stranger)
```

**stranger_test.wav** — a voice nobody enrolled between two enrolled ones.

```
80      stranger_voice = load(AUDIO / "stranger.wav")[: int(12 * SR)]
81      mixed = turns.copy()
82      start = int(3.0 * SR)
83      end = min(len(mixed), start + len(stranger_voice))
84      mixed[start:end] = np.clip(mixed[start:end] + 0.9 * stranger_voice[: end - start], -1, 1)
86      truth["overlap_test.wav"] = truth["turns_test.wav"] + [{"start": 3.0, "end": round(end / SR, 3), "speaker": "stranger"}]
```

- Line 80: only the first 12 s of the stranger clip are used, so the overlap does not cover the whole file.
- Line 81: `.copy()` so the clean turns are not modified.
- Line 84: the stranger is **added** on top of the two-speaker conversation at 0.9 amplitude, then clipped to avoid overflow. This creates genuine simultaneous speech.
- Line 86: the ground truth gains a stranger turn that **overlaps** the ami/nik turns — the evaluator's `overlap_share` then treats sentences whose majority belongs to a different speaker as skipped.

```
88      rng = np.random.default_rng(7)
89      speech_rms = float(np.sqrt(np.mean(turns ** 2)))
90      snr_db = 10.0
91      noise_rms = speech_rms / (10 ** (snr_db / 20))
92      noise = rng.normal(0, noise_rms, len(turns)).astype(np.float32)
93      save(AUDIO / "noisy_test.wav", np.clip(turns + noise, -1, 1))
```

- Line 88: a **fixed seed**, so the noisy clip is identical on every machine — a requirement for comparable numbers.
- Lines 89–91: white noise scaled so that the speech-to-noise ratio is 10 dB. The formula: noise RMS = speech RMS / 10^(SNR/20), because 20·log10(amplitude ratio) = dB.
- Line 93: the same ground truth as `turns_test.wav`, since only noise was added.

```
96      short, truth["short_test.wav"] = assemble([("ami", "ami_short"), ("nik", "nik_short"), ("ami", "ami_short")])
97      save(AUDIO / "short_test.wav", short)
99      silence_clip = silence(4.0)
100     save(AUDIO / "silence_test.wav", silence_clip)
101     truth["silence_test.wav"] = []
```

- Line 96: three sub-second utterances — the `min_speech_s` rule should make them `uncertain`.
- Lines 99–101: pure silence with an **empty** ground truth, which the evaluator reads as "no correct answer to compare against" (`expected is None` → skipped), so the accuracy is undefined and only the timing matters.

```
103     with open(AUDIO / "ground_truth.json", "w", encoding="utf-8") as fh:
104         json.dump(truth, fh, indent=2)
```

One JSON file keyed by clip name, each value a list of `{start, end, speaker}` — the format `run_eval.py:152` and `scripts/probe_turns.py:26` read.

**What it writes:** six WAVs plus `ground_truth.json` in `tests/audio/`. **What it requires:** the turn files in `tests/audio/turns/` (from the cloud TTS) and `tests/audio/stranger.wav`. **Not deterministic** in the sense that the TTS turn files cannot be regenerated from this script alone — they were made by an external service (see the change log in MODULE_DOCS 17.2).
