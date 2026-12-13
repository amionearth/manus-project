# `tests/smoke_cli.py` (99 lines)

**Purpose:** an end-to-end test of the **command line** — the way a human or another program will really use the module. It found two real bugs (the CLI ignoring `--out`, and `render` treating the transcript path as a config path), which is why it exists.

**Imports and why:** `json` (reading the transcripts), `subprocess` (running the CLI as a separate process, which is how it will be used), `sys`, `time` (polling for the background job), `Path`.

```
14  ROOT = Path(__file__).resolve().parent.parent
15  PY = str(ROOT / ".venv" / "Scripts" / "python.exe")
16  AUDIO = ROOT / "tests" / "audio"
17  OUT = ROOT / "tests" / "outputs" / "smoke"
```

Line 15 hard-codes the virtual environment's interpreter — the script only works on a machine with `.venv` in that place (**fragile, but intentional**: it guarantees the child uses the right packages).

```
22  def run(*args: str, timeout: int = 600) -> subprocess.CompletedProcess:
23      return subprocess.run(
24          [PY, "-m", "voice_labeler", *args],
25          cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=timeout,
26      )
```

One helper for every CLI call: runs in the project folder, captures both streams as text with an explicit encoding (Windows would otherwise use cp1252 and mangle names), and kills the child after 10 minutes.

```
29  def check(name: str, ok: bool, detail: str = "") -> None:
30      results.append((name, ok, detail))
31      print(f"{'PASS' if ok else 'FAIL'}  {name}  {detail}")
```

Collects results so the script can exit non-zero if anything failed — it is a test, not a demo.

## The checks

```
36      p = run("list-people")
37      check("list-people", p.returncode == 0 and "p_ami" in p.stdout, ...)
38      p = run("calibrate")
39      check("calibrate", p.returncode == 0 and "same_speaker" in p.stdout, ...)
```

Two read-only commands first: cheap, and they prove the database and the config are usable before anything expensive happens.

```
42      transcript = OUT / "smoke_stranger.json"
43      p = run("process", str(AUDIO / "stranger_test.wav"), "--out", str(transcript))
44      ok = p.returncode == 0 and transcript.exists()
45      data = json.loads(transcript.read_text(encoding="utf-8")) if ok else {}
46      unknown = [s for s in data.get("speakers", []) if s["status"] == "unknown" and s["name"]]
47      check("process stranger -> unknown voice", ok and bool(unknown), ...)
```

Line 43 is the regression test for bug #1: before the fix, `--out` was parsed but never passed on, so the file was written to `outputs\` with a timestamped name and this check failed. Line 46 also requires a non-empty `name`, which distinguishes a real `unknown_voice_N` from a speaker that had no usable voiceprint.

```
49      if unknown:
50          pid = unknown[0]["person_id"]
51          p = run("rename", pid, "--name", "sarah", "--relation", "daughter of ami")
52          check("rename", p.returncode == 0 and "sarah (daughter of ami)" in p.stdout, ...)
54          p = run("render", str(transcript))
55          relabelled = json.loads(p.stdout) if p.returncode == 0 and p.stdout.strip().startswith("{") else {}
56          labels = {u["display_label"] for u in relabelled.get("utterances", [])}
57          check("render old transcript with new name", "sarah (daughter of ami)" in labels, ...)
```

- Line 51: names the stranger "sarah" — the exact story the prompt describes for the family portal.
- Line 54: `render` on the **old** file. This is bug #2's regression test: the old version passed the transcript path to `VoiceLabeler()`, which tried to read it as YAML and crashed.
- Line 55: parses stdout only if it looks like JSON, so a crash becomes a clean FAIL instead of a stack trace.

```
61      p = run("delete", pid, "--yes")
62      check("delete person", p.returncode == 0 and '"deleted": true' in p.stdout, ...)
63      p = run("list-people")
64      check("deleted person is gone", "sarah" not in p.stdout)
```

Deletion is checked twice: the command succeeds, **and** the name is gone from the listing. The string match `'"deleted": true'` depends on `json.dumps` spacing (indent=2 puts a space after the colon) — fragile, but it works and would fail loudly if the output format changed.

```
67      bg_json = OUT / "smoke_bg.json"
68      cancel_flag = OUT / "never.flag"
69      p = run("process", str(AUDIO / "turns_test.wav"), "--out", str(bg_json), "--background", "--cancel-file", str(cancel_flag))
70      started = p.returncode == 0 and "started in background" in p.stdout
71      deadline = time.time() + 300
72      while time.time() < deadline and not bg_json.exists():
73          time.sleep(2)
74      check("background process writes JSON", started and bg_json.exists(), bg_json.name)
```

- Line 69: the cancel flag is named `never.flag` and is never created, so the job runs to completion.
- Lines 71–73: polls every 2 s for up to 5 minutes — a busy-wait, but simple and adequate. The turns clip takes about a minute.
- This is the only test that proves the **detached** process really works and writes its file without a parent watching.

```
78      flag = OUT / "stop.flag"
79      flag.write_text("stop", encoding="utf-8")
80      t0 = time.time()
81      p = run("process", str(AUDIO / "turns_test.wav"), "--cancel-file", str(flag), "--out", str(OUT / "cancelled.json"))
82      flag.unlink(missing_ok=True)
83      check("cancel before first stage", p.returncode == 130 and "cancelled" in (p.stdout + p.stderr), f"exit={p.returncode} in {time.time() - t0:.1f}s")
84      check("cancelled run wrote no JSON", not (OUT / "cancelled.json").exists())
```

- Line 79: the flag exists **before** the run, so the first cancellation check (before diarization) fires — the run is fast, which is why the whole script takes a couple of minutes rather than five.
- Line 83: checks the exit code **and** the message; the detail string reports how long it took, which shows the cancellation was quick.
- Line 84: the important half — **a cancelled run must not leave a partial JSON**, because another module might pick it up. This is the observable promise of MODULE_DOCS section 6.1.
- Line 82: the flag is removed even if the check fails, so a rerun is not immediately cancelled.

```
92      failed = [r for r in results if not r[1]]
93      print(f"\n{len(results) - len(failed)}/{len(results)} checks passed")
94      return 1 if failed else 0
```

Exit code 1 if anything failed, so it can be used in a script.

**Requires:** `voice_labeler.db` with ami and nik already enrolled, and the models cached. **Measured earlier today: 10/10 checks passed.** **Not run while writing this document.**

**What it does not test:** the error paths (a bad person id, a missing file), `preload`, `--background-log`, and two background jobs at once.
