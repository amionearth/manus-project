# `scripts/show_output.py` (14 lines)

**Purpose:** a one-screen view of a transcript JSON file. Not a test, not part of the module — a convenience for inspecting output during development and for producing the tables in MODULE_DOCS section 11.

**Usage:** `python scripts\show_output.py tests\outputs_local\convo.json` — it accepts several files at once.

```
5  for path in sys.argv[1:]:
6      data = json.load(open(path, encoding="utf-8"))
7      print(f"== {path}")
```

Lines 5–7: loops over every argument; `open()` without a context manager (the file is closed at exit; harmless here but a lint smell).

```
8      for s in data["speakers"]:
9          print(f"   speaker {s['speaker_key']}: {s['display_label']} [{s['status']}] "
10               f"score={s['match_score']} speech={s['total_speech_s']}s")
```

Lines 8–10: prints each speaker **exactly as the contract defines it** — `speaker_key` (the diarization label), `display_label` (the human label), `status` (`identified`/`uncertain`/`unknown`), `match_score`, and `total_speech_s`. This is the quickest way to check the contract fields exist and have sensible values after any change.

```
11     for u in data["utterances"]:
12         flag = " OVERLAP" if u["overlap"] else ""
13         print(f"   {u['start']:6.2f}-{u['end']:6.2f} {u['speaker_key']:>10} "
14               f"{u['display_label']:<24}{flag} | {u['text'][:70]}")
```

Lines 11–14: one line per utterance — start, end (two decimals), the diarization key, the label, an `OVERLAP` marker, and the first 70 characters of the text. Line 13 formats `speaker_key` right-aligned in 10 characters and line 14 the label left-aligned in 24, so columns line up.

**Robustness:** it assumes every key exists. A transcript from an older version, or a file truncated by a kill, raises `KeyError`/`JSONDecodeError` — it has no error handling on purpose, so a broken file is obvious rather than silently displayed.

**Known behaviour:** when a person was renamed *after* processing, the file still shows the old label — correct, because the saved JSON is a snapshot; the live label comes from the database (`list-people` / `show`), as described in MODULE_DOCS issue I-5.
