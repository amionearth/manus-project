# `scripts/show_eval.py` (13 lines)

**Purpose:** prints the per-sentence rows of an evaluation report in a readable table — the source of the row-by-row tables in MODULE_DOCS section 11.4. It reads `report.json`, produced by `tests/run_eval.py`; it computes nothing itself.

```
6  report = json.load(open(Path(__file__).parent.parent / "tests" / "outputs" / "eval" / "report.json", encoding="utf-8"))
7  files = sys.argv[1:] or list(report["files"])
```

- Line 6: the report path is **fixed**, relative to the script (`parent.parent` = the project root), so it must be run from anywhere but always reads the same file.
- Line 7: with no arguments, every file in the report; with arguments, only the named clips.

```
8  for name in files:
9      f = report["files"][name]
10     print(f"== {name}  accuracy={f['accuracy']} stranger={f['stranger_utterances']} wrongly_named={f['stranger_wrongly_named']}")
```

Line 10 prints the three headline numbers per clip: accuracy (correct out of compared), how many sentences the stranger actually spoke, and how many of those the module **wrongly named** — the honesty metric the user asked for.

```
11     for r in f["rows"]:
12         mark = "OK " if r["ok"] else "BAD"
13         print(f"   {mark} {r['start']:6.2f}-{r['end']:6.2f} exp={r['expected']:<9} pred={r['predicted']:<22} "
14               f"status={r['status']:<10} score={r['score']} | {r['text'][:50]}")
```

- Line 12: `OK`/`BAD` from the evaluator's own verdict — the script never re-judges.
- Line 13: expected vs predicted label, status, score, and the first 50 characters of the transcript. Rows where `expected` is `None` (overlap or silence) appear with `exp=None` and do not count towards the accuracy, which is visible in the output and is why the accuracy denominators in the report differ between clips.

**Failure mode:** if `run_eval.py` has not been run, line 6 raises `FileNotFoundError` — there is no friendly message. Not part of the module.
