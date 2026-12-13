# `tests/test_integration.py` (65 lines)

**Purpose:** five tests that run the **real models** on the **real test clips** through the public API. They check behaviour, not accuracy numbers (accuracy is `run_eval.py`'s job).

**Imports and why:** `os` (the `RUN_SLOW` switch), `sys`/`Path` (import path), `pytest`, and the pipeline.

```
16  AUDIO = ROOT / "tests" / "audio"
17  pytestmark = pytest.mark.skipif(
18      os.environ.get("RUN_SLOW") != "1", reason="set RUN_SLOW=1 to run model-based tests"
19  )
```

The module-level mark skips **every** test in the file unless `RUN_SLOW=1`. This matters because a normal `pytest` run must stay fast, and because the models need the licence and the token to be present — a CI machine without them would fail for the wrong reason.

## The fixture (lines 22–34)

```
22  @pytest.fixture(scope="module")
23  def lab(tmp_path_factory) -> VoiceLabeler:
24      tmp = tmp_path_factory.mktemp("it")
25      cfg = Config.load()
26      cfg.set("storage.db_path", str(tmp / "it.db"))
27      cfg.set("storage.output_dir", str(tmp / "out"))
28      cfg.set("logging.file", str(tmp / "it.log"))
29      cfg_path = tmp / "config.yaml"
30      cfg.save(cfg_path)
31      labeler = VoiceLabeler(cfg_path)
32      labeler.enroll("ami", "self", AUDIO / "enroll_ami.wav")
33      labeler.enroll("nik", "friend of ami", AUDIO / "enroll_nik.wav")
34      return labeler
```

- Line 23: `scope="module"` means the fixture runs **once** for all five tests, so the models load once (~25 s) instead of five times. This is why the whole file takes about 2.5 minutes.
- Lines 25–28: starts from the real config but redirects the database, the output folder and the log into a pytest temp folder, so the tests can never touch the user's data.
- Line 30: **absolute paths** are written into the temp config. This is the workaround for the `Config.path` behaviour described in issue I-12: a relative path would have been resolved against the temp folder and would have landed somewhere unexpected.
- Lines 32–33: enrols both voices through the public API, which also exercises `enroll`.

## The five tests

```
37  def test_silence_is_almost_free(lab):
38      result = lab.process_audio(AUDIO / "silence_test.wav")
39      assert result["speakers"] == []
40      assert result["utterances"] == []
41      assert result["timings"]["diarization_s"] == 0.0      # models were never run
42      assert result["timings"]["realtime_factor"] < 0.2
```

The silence shortcut. Line 41 is the interesting assertion: it proves no model ran, which is a **performance guarantee**, not just a result check. A regression that started diarizing silence would fail here rather than quietly costing a minute per silent file.

```
45  def test_two_enrolled_speakers_are_identified(lab):
46      result = lab.process_audio(AUDIO / "turns_test.wav")
47      labels = {s["display_label"]: s["status"] for s in result["speakers"]}
48      assert labels.get("ami") == "identified"
49      assert labels.get("nik (friend of ami)") == "identified"
50      assert result["utterances"]
51      assert all(u["person_id"] for u in result["utterances"])
52      assert result["source"]["sha256"]
```

The happy path on the two-speaker clip: both people named, sentences produced, every sentence has a `person_id`, and the hash is present. Note it does **not** assert a particular number of sentences or a particular accuracy — that would make the test brittle; the exact numbers belong in `run_eval.py`.

```
55  def test_stranger_becomes_unknown_voice(lab):
56      result = lab.process_audio(AUDIO / "stranger_test.wav")
57      statuses = {s["display_label"]: s["status"] for s in result["speakers"]}
58      unknown = [k for k, v in statuses.items() if v == "unknown"]
59      assert unknown, f"expected an unknown voice, got {statuses}"
60      assert unknown[0].startswith("unknown_voice_")
```

The unknown-voice path: at least one speaker must come out as `unknown` with a generated name. The assertion message prints the actual statuses, which is what you want when it fails.

Line 58 iterates `statuses.items()`, so `k` is the display label and `v` the status; the label must start with `unknown_voice_`, which proves the **persistent id scheme** was used and not just an empty name. Line 59's message is what made the one failure I saw while building this test readable.

```
63  def test_output_contract_fields(lab):
64      result = lab.process_audio(AUDIO / "turns_test.wav")
65      assert set(result) >= {"module", "version", "source", "speakers", "utterances", "timings"}
66      assert result["module"] == "voice_labeler"
67      assert set(result["timings"]) >= {"vad_s", "diarization_s", "stt_s", "matching_s", "realtime_factor"}
68      for s in result["speakers"]:
69          assert set(s) >= {"speaker_key", "person_id", "name", "relation", "display_label",
70                            "status", "match_score", "best_guess", "total_speech_s"}
71      for u in result["utterances"]:
72          assert set(u) >= {"id", "start", "end", "speaker_key", "person_id", "display_label",
73                            "text", "label_confidence", "overlap"}
```

The contract test — this is the one that protects **other modules**. Every field documented in MODULE_DOCS section 3.2 is asserted here, so removing or renaming a field breaks a test instead of breaking `memory_core` silently. `>=` is used on purpose: extra fields are allowed, missing ones are not.

```
76  def test_cancellation_between_stages(lab):
79      event = threading.Event()
80      event.set()
81      with pytest.raises(CancelledError):
82          lab.process_audio(AUDIO / "turns_test.wav", cancel_event=event)
```

Sets the event **before** the call, so the first cancellation check (before diarization) fires. That makes the test fast — it never runs the models — while still proving the cancellation path raises the right exception. It does not test cancelling *during* a stage, because that is not supported by design.

**What is not tested here:** the unknown-voice reuse across files, the forced speaker count, adaptive updates (off by default), and error paths. **Result measured now: 5 passed** (part of the 19 passed / 171.20 s run).
