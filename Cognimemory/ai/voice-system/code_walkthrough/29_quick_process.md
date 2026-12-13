# `scripts/quick_process.py` (21 lines)

**Purpose:** the shortest way to run a real file through the module with the **evaluation database** and print the result — one line of setup, one call. Used during development to see the effect of a change in under a minute (well, under a minute plus two to four minutes of CPU work).

```
6  ROOT = Path(__file__).resolve().parent.parent
7  sys.path.insert(0, str(ROOT))
9  from voice_labeler.pipeline import VoiceLabeler  # noqa: E402
```

Lines 6–9: same `sys.path` trick as the probes, so it runs as a plain script.

```
11  lab = VoiceLabeler(ROOT / "tests" / "eval_config.yaml")
12  for arg in sys.argv[1:]:
13      path = Path(arg) if Path(arg).is_absolute() else ROOT / "tests" / "audio" / arg
14      result = lab.process_audio(path, output_path=ROOT / "tests" / "outputs" / "eval" / f"{path.stem}.json")
```

- Line 11: constructs the labeler with `tests/eval_config.yaml` — the config whose database already contains the enrolled voices. Creating the labeler **loads all models**; every file in the loop then reuses them (the "load once, reuse" requirement).
- Line 13: a bare name is looked up in `tests/audio/`, an absolute path is used as given.
- Line 14: the transcript is written to `tests\outputs\eval\<name>.json`. **Warning:** running this on the same name as a file that `run_eval.py` produced **overwrites the evaluation output**. During the work this was avoided by using the `doc_demo` folder for the documentation demo.

```
15      print(f"== {path.name}")
16      for s in result["speakers"]:
17          print(f"   {s['speaker_key']}: {s['display_label']} [{s['status']}] {s['match_score']} speech={s['total_speech_s']}s")
18      for u in result["utterances"]:
19          flag = " OVERLAP" if u["overlap"] else ""
20          print(f"   {u['start']:6.2f}-{u['end']:6.2f} {u['display_label']:<24}{flag} | {u['text'][:60]}")
21      print("   timings:", json.dumps(result["timings"]))
```

- Lines 16–17: the speakers block, one line per speaker.
- Lines 18–20: the sentences, with the overlap marker.
- Line 21: the `timings` dict printed as JSON — the quickest way to see whether a change made processing slower.

**Note:** it uses the **returned dict**, not the JSON file, so what it prints is exactly the contract object; the file is a side effect.

**Dev-only:** not imported by the module or by the tests; depends on `tests/eval_config.yaml` and on that database being enrolled.
