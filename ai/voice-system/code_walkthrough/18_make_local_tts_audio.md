# `tests/make_local_tts_audio.py` (50 lines)

**Purpose:** builds the **local-TTS** test material: two enrolment clips and one 8-turn conversation with **three** distinct Kokoro voices, plus its ground truth. This is the audio behind MODULE_DOCS section 11.3 and `LOCAL_TTS_E2E_REPORT.md`.

**Imports and why:** `json`, `time` (total synthesis time), `numpy` and `soundfile` (arrays and WAV), `kokoro.KPipeline` (the TTS model).

**Who calls it:** a human, once. It needs `kokoro` installed (optional dependency) and writes into `tests/audio_local/`. **Requires the folder to exist** — `sf.write` does not create directories, which is exactly the error I hit on the very first run.

```
11  SR = 24000
12  OUT = "tests/audio_local"
13  PIPES = {}
14  def say(text, voice):
15      if voice[0] not in PIPES:
16          PIPES[voice[0]] = KPipeline(lang_code=voice[0])
17      return np.concatenate([a for _, _, a in PIPES[voice[0]](text, voice=voice)])
```

- Line 11: Kokoro outputs 24 kHz, unlike the 16 kHz the module uses — the module resamples on load, which also exercises that code path.
- Lines 13–16: one `KPipeline` **per language code** (`af_*` → `a`, `bm_*` → `b`), cached, because loading a pipeline takes a second or two.
- Line 17: the generator yields `(graphemes, phonemes, audio)` triples; only the audio is kept, and the chunks of a long text are concatenated into one array.

```
20  ENROLL = {
21      "ami": ("af_heart", "Hello, my name is ami. I am the person who lives here, ..."),
22      "nik": ("am_michael", "Hello, my name is nik and I am a friend of ami. ..."),
23  }
```

Two long paragraphs (~60 words each) so each clip has 15–17 s of speech, comfortably above the 10 s recommendation. The texts are written in character — the memory aid's patient and her friend — because the enrolment clip is also a realistic sample of the words the system will hear.

```
24  SCRIPT = [
25      ("ami", "af_heart", "Good morning, Nik. I slept well last night and I feel ready for the day."),
...
30      ("stranger", "bm_george", "Excuse me, I am looking for the community centre. Is it on this street?"),
...
32  ]
```

Eight lines: ami and nik alternate for five turns, a **third voice** (`bm_george`, British male — deliberately very different from the two American voices) interrupts, then nik and ami answer. The stranger is **never enrolled**, which is the point of the test.

```
34  GAP = 0.6
35  t0 = time.perf_counter()
36  for name, (voice, text) in ENROLL.items():
37      sf.write(f"{OUT}/enroll_{name}.wav", say(text, voice), SR, subtype="PCM_16")
```

Line 34: 0.6 s gaps — deliberately **equal** to `utterances.max_gap_s`, so the turn separation is a genuine test rather than a comfortable margin.

```
38  convo, cursor, turns = np.zeros(int(0.5 * SR), np.float32), 0.5, []
39  for i, (spk, voice, text) in enumerate(SCRIPT):
40      a = say(text, voice)
41      sf.write(f"{OUT}/turn_{i}_{spk}.wav", a, SR, subtype="PCM_16")
42      convo = np.concatenate([convo, a, np.zeros(int(GAP * SR), np.float32)])
43      turns.append({"turn": i, "speaker": spk, "start_s": round(cursor, 2),
44                    "end_s": round(cursor + len(a) / SR, 2), "text": text})
45      cursor += len(a) / SR + GAP
```

- Line 38: 0.5 s lead-in and a running `cursor`, the same approach as `make_test_audio.assemble`.
- Line 41: each turn is also saved separately, so a single turn can be inspected or reused.
- Line 42: `np.concatenate` in a loop is O(n²) in memory copying, which is irrelevant at 40 s but would be slow for a long script.
- Lines 43–45: ground truth written **as the audio is assembled**, with `start_s`/`end_s` (note the different key names from `tests/audio/ground_truth.json`, which uses `start`/`end` — a real inconsistency between the two generators; each consumer knows its own format).

```
46  sf.write(f"{OUT}/convo.wav", convo, SR, subtype="PCM_16")
47  gt = {"generated_by": "hexgrad/Kokoro-82M via kokoro 0.9.4, local CPU", "gap_s": GAP,
48        "duration_s": round(len(convo) / SR, 2), "turns": turns}
49  json.dump(gt, open(f"{OUT}/ground_truth.json", "w"), indent=2)
50  print(...)
```

Line 47: the file records **which model and version made it** — essential honesty for a synthetic test set. Line 49 uses `open(...)` without a context manager (a small style flaw; the file is closed at process exit). The final lines print the conversation table that appears in `LOCAL_TTS_E2E_REPORT.md` section 2.

**Measured:** the whole script (two enrolment clips plus eight turns, all synthesised on the CPU) took well under a minute; the resulting `convo.wav` is 40.30 s and its SHA-256 is `e94a529a1020…`.

**Weakness of the material itself:** Kokoro voices are cleaner than any real room recording, so the numbers are an upper bound — stated at the top of the E2E report.
