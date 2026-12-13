# `scripts/tts_local.py` (117 lines)

**Purpose:** a small command-line wrapper around **local Kokoro-82M** text-to-speech. It has two jobs: making the test material, and the final step of the end-to-end test — reading a finished transcript aloud, announcing each speaker before their words.

It is **not** part of the module: `voice_labeler` never imports it, and the module works without `kokoro` installed.

**Imports and why:** `argparse`, `json`, `time`, `pathlib.Path`, `numpy`, `soundfile`. `kokoro.KPipeline` is imported inside the class, so `--help` works without the package.

```
20  SAMPLE_RATE = 24_000
21  DEFAULT_VOICES = {"ami": "af_heart", "nik": "am_michael", "stranger": "bm_george", "narrator": "af_bella"}
22  VOICE_LANG = {"af": "a", "am": "a", "bf": "b", "bm": "b", "ef": "e", ...}
```

- Line 20: Kokoro's native rate.
- Line 21: the mapping from **people** to **voices** used by the test; `narrator` is the fallback for any label not in the map (for example a renamed person).
- Line 22: Kokoro chooses a pipeline by the **first letter** of the voice name (the language), which is why one pipeline is cached per letter.

## `class KokoroTTS` (lines 25–57)

```
27      def __init__(self):
28          self._pipelines: dict[str, object] = {}
29          self.load_time_s: float | None = None
31      def _pipeline(self, voice: str):
32          from kokoro import KPipeline
34          lang = VOICE_LANG.get(voice[:2], "a")
35          if lang not in self._pipelines:
36              t0 = time.perf_counter()
37              self._pipelines[lang] = KPipeline(lang_code=lang)
38              self.load_time_s = (self.load_time_s or 0.0) + time.perf_counter() - t0
39          return self._pipelines[lang]
```

- Line 34: `voice[:2]` is the prefix (`af`, `bm`); an unknown prefix defaults to American English rather than crashing.
- Lines 35–38: lazy loading per language, with the load time accumulated so the report can show the cost.

```
41      def synth(self, text, voice="af_heart", speed=1.0) -> np.ndarray:
42          pipeline = self._pipeline(voice)
43          chunks = []
44          for _, _, audio in pipeline(text, voice=voice, speed=speed):
45              chunks.append(np.asarray(audio, dtype=np.float32))
46          if not chunks:
47              return np.zeros(0, dtype=np.float32)
48          return np.concatenate(chunks)
```

- Line 44: Kokoro splits a long text into chunks (by sentence, roughly) and yields `(graphemes, phonemes, audio)`; the whole text is consumed here, so the work happens inside the loop.
- Lines 46–47: empty text gives an empty array instead of a `ValueError` from `concatenate`.

```
50      def save(self, audio, path) -> Path:
51          path = Path(path)
52          path.parent.mkdir(parents=True, exist_ok=True)
53          sf.write(str(path), audio, SAMPLE_RATE, subtype="PCM_16")
54          return path
```

Line 52 creates the folder — the lesson from the first failed run, where `soundfile` refused to write into `tests/audio_local/` because it did not exist.

## `narrate_transcript(tts, transcript, voices, gap_s=0.5)` (lines 60–78)

```
61      parts = [np.zeros(int(0.3 * SAMPLE_RATE), dtype=np.float32)]
62      log = []
63      for utt in transcript.get("utterances", []):
64          label = utt.get("display_label") or "unknown"
65          voice = voices.get(label, voices.get("narrator", "af_bella"))
66          said = f"{label} says. {utt['text']}"
67          t0 = time.perf_counter()
68          audio = tts.synth(said, voice=voice)
69          log.append({"utterance_id": ..., "label": label, "voice": voice, "text": said,
71                      "audio_s": ..., "synth_s": ...})
73          parts.append(audio)
74          parts.append(np.zeros(int(gap_s * SAMPLE_RATE), dtype=np.float32))
75      return np.concatenate(parts) if parts else np.zeros(0, dtype=np.float32), log
```

- Line 61: a small lead-in so the file does not start abruptly.
- Line 64: the **label as produced by the module**, not the ground truth — so the read-back is an honest rendering, including the module's mistakes.
- Line 65: an unknown label (a renamed person, `"unknown"`) falls back to the narrator voice instead of failing.
- Line 66: the announcement, e.g. `"nik (friend of ami) says. That is good to hear."`.
- Lines 73–74: audio plus a gap, so the next announcement does not run into the previous sentence.

## `main()` (lines 81–117)

```
83      parser.add_argument("--voice", default="af_heart")
84      parser.add_argument("--text")
85      parser.add_argument("--script", help="JSON list of {speaker, text}")
86      parser.add_argument("--transcript", help="voice_labeler transcript JSON to read aloud")
87      parser.add_argument("--voices", default=json.dumps(DEFAULT_VOICES), ...)
88      parser.add_argument("--out", required=True)
89      parser.add_argument("--speed", type=float, default=1.0)
```

Three mutually exclusive modes: `--text` (one phrase), `--script` (a list of lines) and `--transcript` (read a real transcript). `--out` is the only required argument. `--voices` is a JSON string rather than a file so a one-off remapping needs no temporary file.

```
93      if args.transcript:
94          data = json.loads(Path(args.transcript).read_text(encoding="utf-8"))
95          audio, log = narrate_transcript(tts, data, voices)
96          meta = {"mode": "transcript", "utterances": log}
97      elif args.script:
98          script = json.loads(Path(args.script).read_text(encoding="utf-8"))
...
106         meta = {"mode": "script", "lines": log}
107     else:
108         audio = tts.synth(args.text or "", voice=args.voice, speed=args.speed)
109         meta = {"mode": "text", "voice": args.voice}
```

- Lines 93–96: the read-back mode; the per-utterance log records which voice said which text and how long it took.
- Lines 97–106: the script mode, with a 0.3 s gap between lines (used to make the individual turn clips).
- Lines 107–109: the single-phrase mode used for the very first smoke test.

```
111     tts.save(audio, args.out)
112     meta.update({"model": "hexgrad/Kokoro-82M (kokoro 0.9.4)", "out": ..., "duration_s": ..., "wall_s": ..., "load_s": ...})
116     print(json.dumps(meta, indent=2, ensure_ascii=False))
```

Line 112 records the exact model string, so every generated file carries its provenance in the printed report.

**Measured:** the smoke phrase produced 3.42 s of audio; the 14-utterance read-back produced 64.8 s (`tests/outputs_local/readback.wav`).

**Notes:** the module string is hard-coded to the version installed here (`kokoro 0.9.4`); on another machine it would be wrong — it should be read from `importlib.metadata.version("kokoro")`. Flagged, not fixed.
