# `tests/run_eval.py` (217 lines)

**Purpose:** the honest measurement. It processes six ground-truth clips through the real pipeline and prints accuracy, how often a stranger was given a known name, the realtime factor and the peak RAM. It is the source of the numbers in MODULE_DOCS section 11.4 and of `tests/outputs/eval/report.json`.

**Imports and why:** `json` (the ground truth and the report), `statistics` (the mean RTF), `sys` (import path), `threading`/`time` (the RAM sampler and wall clock), `Path`, `psutil` (reading memory), and the pipeline.

```
33  AUDIO = ROOT / "tests" / "audio"
34  OUT = ROOT / "tests" / "outputs" / "eval"
35  ORDER = ["turns_test.wav", "short_test.wav", "stranger_test.wav",
36           "overlap_test.wav", "noisy_test.wav", "silence_test.wav"]
```

Line 35: a **fixed order**, from easy to hard, so two runs are comparable and the log reads like a story. Silence is last because it is the cheapest.

## `class RamSampler` (lines 39–66)

```
39  class RamSampler:
40      def __init__(self):
41          self.peak = 0
42          self._stop = threading.Event()
43          self._proc = psutil.Process()
44          self._thread = threading.Thread(target=self._run, daemon=True)
45
46      def _run(self):
47          while not self._stop.is_set():
48              try:
49                  rss = self._proc.memory_info().rss
50                  for child in self._proc.children(recursive=True):
51                      try:
52                          rss += child.memory_info().rss
53                      except psutil.Error:
54                          pass
55                  self.peak = max(self.peak, rss)
56              except psutil.Error:
57                  pass
58              self._stop.wait(0.1)
```

- Line 43: samples **this** process.
- Lines 50–54: **adds every child process**, because torch may spawn workers; missing them would understate the peak. A child that exits between listing and reading raises `psutil.Error`, which is ignored.
- Line 58: `Event.wait(0.1)` is a sleep that can be interrupted immediately when `__exit__` sets the event — better than `time.sleep`, which would delay shutdown by up to 0.1 s.

```
60      def __enter__(self):
61          self._thread.start()
62          return self
64      def __exit__(self, *exc):
65          self._stop.set()
66          self._thread.join(timeout=2)
```

A context manager, so `with RamSampler() as ram:` wraps exactly the processing call. `join(timeout=2)` guarantees the program cannot hang on a stuck thread.

## `overlap_share(utt, gt)` (lines 69–77)

```
69  def overlap_share(utt: dict, gt: list[dict]) -> tuple[str | None, float]:
71      span = max(1e-6, utt["end"] - utt["start"])
72      best, best_overlap = None, 0.0
73      for g in gt:
74          ov = min(utt["end"], g["end"]) - max(utt["start"], g["start"])
75          if ov > best_overlap:
76              best, best_overlap = g["speaker"], ov
77      return best, best_overlap / span
```

For each produced sentence, finds the ground-truth turn it overlaps most and returns that speaker plus **what fraction of the sentence** they cover. `max(1e-6, ...)` avoids a division by zero for a zero-length sentence. This fraction is what the evaluation uses to decide whether a sentence is scoreable at all.

## `evaluate_file(result, gt)` (lines 80–123)

```
81      by_key = {s["speaker_key"]: s for s in result["speakers"]}
82      evaluated = correct = uncertain = stranger_total = stranger_named = 0
83      skipped = 0
84      rows = []
85      for utt in result["utterances"]:
86          expected, share = overlap_share(utt, gt)
87          speaker = by_key.get(utt["speaker_key"], {})
88          predicted_name = speaker.get("name") or None
89          status = speaker.get("status")
90          if expected is None or share < 0.5:
91              skipped += 1
92              continue
```

- Lines 90–92: **the fairness rule.** A sentence that is less than 50 % covered by any single ground-truth turn (a sentence straddling a speaker change) is **skipped**, not counted as wrong. This is why the totals say "4 utterances that straddle a speaker change are excluded" — and it is stated openly rather than hidden.

```
93          evaluated += 1
94          if status == "uncertain":
95              uncertain += 1
96          ok = False
97          if expected == "stranger":
98              stranger_total += 1
99              ok = status != "identified"          # unknown or uncertain is fine
100             if status == "identified":
101                 stranger_named += 1
102         else:
103             ok = status == "identified" and predicted_name == expected
104         correct += int(ok)
```

- Lines 97–101: for a stranger, **anything except a known name counts as correct** — "unknown" and "uncertain" both protect the patient. `stranger_named` counts the dangerous case separately, which is why the report can say "4 of 8 stranger utterances were wrongly named".
- Line 103: for a real person, the name must match exactly, and the status must be `identified` (an "uncertain" guess does not count as correct).

```
105         rows.append({"start": ..., "end": ..., "text": ..., "expected": expected,
109                    "predicted": utt["display_label"], "status": status,
111                    "score": speaker.get("match_score"), "ok": ok, "overlap": utt["overlap"]})
```

Every sentence is recorded with its verdict, so `scripts/show_eval.py` can print exactly what went wrong where — the audit trail behind every number.

## `main()` (lines 126–217)

```
128     db = ROOT / "tests" / "eval.db"
129     if db.exists():
130         db.unlink()
132     base = Config.load()
133     base.set("storage.db_path", str(db))
134     base.set("storage.output_dir", str(OUT))
135     base.set("logging.file", str(ROOT / "tests" / "eval.log"))
136     cfg_path = ROOT / "tests" / "eval_config.yaml"
137     base.save(cfg_path)
```

- Lines 128–130: **deletes the old evaluation database first**, so each run starts from zero unknown voices and the numbers are comparable.
- Lines 132–137: writes the modified config next to the outputs, which also documents exactly what settings produced the numbers.

```
139     lab = VoiceLabeler(cfg_path)
141     load_times = lab.preload()
144     enroll = {}
145     for name, relation, clip in [("ami", "self", AUDIO / "enroll_ami.wav"), ("nik", "friend of ami", AUDIO / "enroll_nik.wav")]:
149         enroll[name] = lab.enroll(name, relation, clip)
```

Line 141 loads the models **before** the timer starts, so the reported RTF measures processing, not model loading — and `load_times` is reported separately.

```
157     for fname in ORDER:
159         with RamSampler() as ram:
160             t0 = time.perf_counter()
161             result = lab.process_audio(path, output_path=OUT / f"{path.stem}.json")
162             wall = time.perf_counter() - t0
164         metrics = evaluate_file(result, gt_all.get(fname, []))
165         duration = result["source"]["duration_s"]
166         metrics.update({"duration_s": duration, "wall_s": round(wall, 2),
168                        "realtime_factor": round(wall / duration, 2) if duration else 0.0,
169                        "stage_rtf": result["timings"]["realtime_factor"],
170                        "peak_ram_mb": round(ram.peak / 1e6, 1),
171                        "speakers": [{k: s[k] for k in ("speaker_key", "display_label", "status", "match_score", "total_speech_s")} for s in result["speakers"]],
177                        "n_utterances": len(result["utterances"]),
178                        "n_overlap_flagged": sum(1 for u in result["utterances"] if u["overlap"]),
179                        "errors": result["errors"]})
```

- Lines 159–162: the sampler wraps **only** the processing call.
- Line 169: two RTFs are kept — `realtime_factor` (wall clock, including hashing and JSON writing) and `stage_rtf` (the module's own number). They should be nearly equal; a big gap would mean time is spent outside the pipeline.
- Line 170: `ram.peak` is in **bytes**, divided by 1e6 → "MB" in the decimal sense (so slightly larger numbers than MiB).
- Lines 195–196: prints a per-speaker summary, which is where the real numbers in MODULE_DOCS came from.

```
198     report["totals"] = {
199         "evaluated_utterances": tot_eval, "correct": tot_correct,
201         "accuracy": (tot_correct / tot_eval) if tot_eval else None,
202         "stranger_utterances": tot_stranger, "stranger_wrongly_named": tot_named,
204         "mean_realtime_factor": round(statistics.mean(rtfs), 2) if rtfs else None,
205         "max_peak_ram_mb": max(rams) if rams else None,
206         "model_load_s": {k: round(v, 1) for k, v in load_times.items()},
207     }
208     (OUT / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
```

`max_peak_ram_mb` (not the mean) is reported because the budget question is "what is the worst case". Everything is written to `report.json`, which is the file other documents quote.

**Measured result (earlier today):** 37/46 = 80.4 %, 4 of 8 stranger utterances wrongly named, mean RTF 1.85, max peak RAM 2.6 GB, load times `{diarization: 17.7, embedding: 0.5, whisper: 1.9}`.

**What it does not measure:** CPU utilisation, disk I/O, accuracy per word (only per sentence label), or anything about a file longer than 23 s.
