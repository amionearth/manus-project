# `voice_labeler/stt.py` (31 lines)

**Purpose:** one function that runs faster-whisper and returns the words with timestamps. Kept deliberately thin so that swapping the transcription engine means rewriting one function.

**Imports and why:** `logging` (module logger), `numpy` (the type of the audio argument). `faster_whisper` itself is not imported here — the model object is passed in already loaded by `ModelManager.whisper()`.

**Who calls it:** `pipeline.py:225` inside the `stt` stage; `pipeline` catches any exception from it and records a non-fatal error.

```
11  def transcribe(model, audio: np.ndarray, cfg) -> dict:
12      """Return {"words": [...], "text": str, "language": str}."""
13      language = cfg.get("stt.language")
14      segments, info = model.transcribe(
15          audio,
16          beam_size=int(cfg.get("stt.beam_size", 5)),
17          language=language,
18          word_timestamps=bool(cfg.get("stt.word_timestamps", True)),
19          vad_filter=bool(cfg.get("stt.vad_filter", False)),
20          condition_on_previous_text=bool(cfg.get("stt.condition_on_previous_text", False)),
21      )
```

- Line 13: `None` means auto-detect; a string such as `"en"` forces the language. Forcing a wrong language is one of the worst things you can do to Whisper's output, which is why the default is auto.
- Line 14: `model.transcribe` is a **generator-based** API — the call returns almost immediately, and the actual work happens while iterating `segments` at line 24. This is why the timing around `transcribe()` in the pipeline is accurate.
- Line 16: `beam_size=5` is Whisper's default and a good speed/accuracy compromise on CPU.
- Line 18: `word_timestamps=True` is **required** for this module: sentence building needs per-word times to assign speakers. Turning it off would put every word of a segment at the segment's start.
- Line 19: `vad_filter=False` because the module already ran its own VAD; running Whisper's too would trim the audio twice and could lose short words at the edges.
- Line 20: `condition_on_previous_text=False` stops Whisper from carrying a wrong guess forward through the whole file — the usual cause of repeated hallucinated sentences.

```
22      words: list[dict] = []
23      texts: list[str] = []
24      for seg in segments:  # generator: this is where the work happens
25          texts.append(seg.text)
26          for w in seg.words or []:
27              if w.word is None:
28                  continue
29              words.append({"start": float(w.start), "end": float(w.end), "word": w.word})
```

- Line 24: iterating here is the expensive part — 17.9–19.7 s for the 40 s test file.
- Line 25: the segment text is kept only for the whole-file text; the per-sentence text is rebuilt from words later (`utterances._join_words`).
- Line 26: `seg.words or []` guards against a segment without words (possible when `word_timestamps` is off or on silence).
- Lines 27–28: `w.word is None` happens at the edges of a segment; skipping keeps the list clean.
- Line 29: converted to plain floats and a dict, so nothing downstream depends on faster-whisper's objects.

```
30      log.info("stt: %d words, language=%s", len(words), getattr(info, "language", "?"))
31      return {
32          "words": words,
33          "text": "".join(texts).strip(),
34          "language": getattr(info, "language", None),
35          "language_probability": float(getattr(info, "language_probability", 0.0) or 0.0),
36      }
```

- Line 30: the log line quoted in the failure guide (`stt: 97 words, language=en`).
- Line 33: `"".join` without a space is correct here because Whisper's segment texts already start with a space.
- Lines 34–35: `getattr` with defaults keeps the function working if a future faster-whisper version renames these fields.

**Side effects:** CPU and RAM only; nothing is written. **Exceptions:** any faster-whisper error (missing model file, out-of-memory, unsupported compute type) propagates to the caller, which treats it as a non-fatal stage error.

**What is missing:** no language allow-list, no per-segment confidence, no handling of audio longer than Whisper's 30 s window (faster-whisper chunks internally, so this is fine, but it means the timestamps of a very long file come back in one long list).
