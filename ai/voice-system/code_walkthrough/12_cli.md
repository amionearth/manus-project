# `voice_labeler/cli.py` (162 lines)

**Purpose:** the command-line front end: argument parsing, the eight subcommands (`enroll`, `process`, `rename`, `delete`, `list-people`, `calibrate`, `render`, `preload`), background launching and cooperative cancellation.

**Imports and why:**
- `argparse` — parsing.
- `json` — pretty-printing results.
- `subprocess`, `sys` — launching the detached background process.
- `threading`, `time` — the cancel-file watcher thread.
- `Path` — paths.
- `.pipeline.CancelledError, VoiceLabeler` — the API.

**Who calls it:** `voice_labeler/__main__.py:3`, `tests/smoke_cli.py:24` (through `python -m`).

## Helpers (lines 25–42)

```
25  def _print(obj) -> None:
26      print(json.dumps(obj, ensure_ascii=False, indent=2))
```

Every command prints JSON, so the output is machine-readable and identical to what the API returns. `ensure_ascii=False` keeps names with accents readable in the terminal.

```
31  def _watch_cancel_file(path: Path, event: threading.Event) -> threading.Thread:
32      def loop() -> None:
33          while not event.is_set():
34              if path.exists():
35                  event.set()
36                  return
37              time.sleep(0.2)
39      thread = threading.Thread(target=loop, daemon=True)
40      thread.start()
41      return thread
```

Polls for the cancel file every 0.2 s and sets the event when it appears. `daemon=True` means the thread never keeps the process alive after the main work is done. It is **never stopped explicitly** — when the event is set it returns, and if the work finishes first the process exits and the daemon thread dies with it.

## `cmd_enroll` (lines 44–47)

```
44  def cmd_enroll(args) -> int:
45      lab = VoiceLabeler(args.config)
46      _print(lab.enroll(args.name, args.relation, args.audio))
47      return 0
```

Three lines: build the labeler (which loads the config and opens the database), call the API, print. Every simple command follows this pattern, which is why the CLI has no logic of its own to get wrong.

## `cmd_process` (lines 50–91)

### Background branch (lines 51–75)

```
51      if args.background:
52          cmd = [sys.executable, "-m", "voice_labeler", "process", str(Path(args.audio).resolve())]
53          if args.captured_at: cmd += ["--captured-at", args.captured_at]
55          if args.out: cmd += ["--out", str(Path(args.out).resolve())]
57          if args.cancel_file: cmd += ["--cancel-file", str(Path(args.cancel_file).resolve())]
59          if args.config: cmd += ["--config", str(Path(args.config).resolve())]
61          log_path = Path(args.background_log or (Path(args.audio).with_suffix(".background.log")))
62          creationflags = 0
63          if sys.platform == "win32":
64              creationflags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
65          with open(log_path, "ab") as log_fh:
66              proc = subprocess.Popen(cmd, stdout=log_fh, stderr=subprocess.STDOUT, creationflags=creationflags)
67          _print({"status": "started in background", "pid": proc.pid, "log": str(log_path), "cancel_with": ...})
75          return 0
```

- Line 52: re-launches **itself** with `sys.executable`, which guarantees the background job uses the same virtual environment and the same module.
- Lines 53–59: every path is resolved to an absolute one, because the child inherits the current directory only by luck — if the parent's terminal closes, relative paths could break.
- Line 61: the log file defaults to `<audio>.background.log`, which is where the failure guide tells the operator to look.
- Lines 62–64: on Windows, `DETACHED_PROCESS` + `CREATE_NEW_PROCESS_GROUP` make the child survive the parent's exit and ignore Ctrl-C sent to the parent's group.
- Line 66: both stdout and stderr go to the log file (the module logs to stderr through the console handler). `"ab"` appends, so repeated runs accumulate.
- Line 67: the parent returns immediately with the pid — the caller can poll for the JSON file.

**Not handled:** the child failing to start (a `Popen` error would propagate), and the log file being locked by another process.

### Foreground branch (lines 77–91)

```
77      lab = VoiceLabeler(args.config)
78      cancel = threading.Event()
79      if args.cancel_file:
80          _watch_cancel_file(Path(args.cancel_file), cancel)
81      try:
82          result = lab.process_audio(args.audio, args.captured_at, cancel_event=cancel, output_path=args.out)
85      except CancelledError as exc:
86          print(f"cancelled: {exc}", file=sys.stderr)
87          return 130
88      _print(result)
89      if lab.last_json_path:
90          print(f"\ntranscript written to: {lab.last_json_path}", file=sys.stderr)
91      return 0
```

- Lines 79–80: the watcher runs only when a cancel file was named.
- Line 82: **the fix for a real bug** — the original version dropped `args.out`, so `--out` was silently ignored (found by `smoke_cli.py`, section 17.2 of MODULE_DOCS).
- Lines 85–87: a cancellation is not an error: exit code 130 (the Unix convention for SIGINT) and a one-line message. `smoke_cli.py:85-90` checks both the code and that no JSON was written.
- Line 89–90: the file path goes to **stderr**, so stdout stays pure JSON for a caller that parses it.

## `cmd_rename` / `cmd_delete` (lines 94–108)

```
94  def cmd_rename(args) -> int:
95      lab = VoiceLabeler(args.config)
96      _print(lab.rename_person(args.person_id, args.name, args.relation))
97      return 0
99  def cmd_delete(args) -> int:
100     lab = VoiceLabeler(args.config)
101     if not args.yes:
102         answer = input(f"Delete {args.person_id} and all their voiceprints? [y/N] ").strip().lower()
103         if answer not in ("y", "yes"):
104             print("aborted")
105             return 1
106     _print(lab.delete_person(args.person_id))
107     return 0
```

`delete` is the only interactive command: without `--yes` it asks, and anything other than `y`/`yes` aborts with exit code 1. That protects against a typo destroying a voiceprint. **Edge case:** `input()` raises `EOFError` if stdin is closed (for example when run from a scheduler) — that would propagate to the generic handler and print `error: ...`.

## `cmd_list` (lines 111–120)

```
111 def cmd_list(args) -> int:
112     lab = VoiceLabeler(args.config)
113     people = lab.list_people()
114     if not people:
115         print("no people enrolled yet")
116         return 0
117     width = max(len(p["person_id"]) for p in people)
118     for p in people:
119         print(f"{p['person_id']:<{width}}  {p['kind']:<8} {p['display_label']:<32} prints={p['n_voiceprints']}")
```

The only command that prints a **table** instead of JSON, because it is for humans. Line 117 computes the column width from the longest id so the columns line up. **Real output:**

```
p_unknown_voice_1    known    sarah (daughter of ami)          prints=1
p_unknown_voice_1_2  unknown  unknown_voice_1                  prints=1
```

## `cmd_calibrate`, `cmd_render`, `cmd_preload` (lines 123–139)

```
123 def cmd_calibrate(args) -> int:
124     lab = VoiceLabeler(args.config)
125     _print(lab.calibrate())
126     return 0
129 def cmd_render(args) -> int:
130     lab = VoiceLabeler(args.config)
131     data = lab.render_transcript(args.json_path)
132     _print(data)
133     return 0
136 def cmd_preload(args) -> int:
137     lab = VoiceLabeler(args.config)
138     _print({"load_times_s": lab.preload()})
139     return 0
```

- `render` takes the **transcript** path (line 131) — this is the second bug that was found and fixed: an earlier version passed the transcript path to `VoiceLabeler()` as if it were a config file.
- `preload` wraps the timings in `{"load_times_s": ...}` so the output is a JSON object rather than a bare number map.

## `build_parser()` (lines 142–185)

```
142 def build_parser() -> argparse.ArgumentParser:
143     parser = argparse.ArgumentParser(prog="voice_labeler", description="Offline speaker-labelled transcription")
144     parser.add_argument("--config", help="path to config.yaml")
145     sub = parser.add_subparsers(dest="command", required=True)
```

- Line 144: `--config` is a **global** option, so it must come **before** the subcommand (`python -m voice_labeler --config x.yaml process ...`). That is a common trip-up.
- Line 145: `required=True` means a bare `python -m voice_labeler` prints usage and exits with code 2.

Each subparser is a few `add_argument` calls; the interesting ones:

- `enroll`: `--name` and `--audio` are required, `--relation` defaults to `""` (which then triggers the "self" shortcut for "ami" inside the pipeline).
- `process`: the audio path is positional; `--background`, `--background-log`, `--cancel-file`, `--out`, `--captured-at` are optional.
- `rename`: positional `person_id`, required `--name` and `--relation` — the relation is **required** here, unlike in `enroll`.
- `delete`: `--yes` skips the prompt.
- `render`: a positional `json_path`.

`set_defaults(func=...)` on each subparser is what lets `main` dispatch with one line.

## `main(argv=None)` (lines 188–201)

```
188 def main(argv: list[str] | None = None) -> int:
189     args = build_parser().parse_args(argv)
190     try:
191         return args.func(args)
192     except KeyboardInterrupt:
193         print("interrupted", file=sys.stderr)
194         return 130
195     except Exception as exc:  # noqa: BLE001
196         print(f"error: {exc}", file=sys.stderr)
197         return 1
```

- Line 189: `argv=None` means "use `sys.argv`", which is what `__main__.py` relies on.
- Line 191: the dispatch.
- Lines 192–194: Ctrl-C is reported like a cancellation.
- Lines 195–197: **the catch-all**. Every exception becomes `error: <message>` on stderr and exit code 1. That is friendly for a user but hides tracebacks — for debugging, run the API directly or look at the log file, which keeps the full stack only if the logging level is DEBUG (it is not by default). This is a deliberate trade-off worth telling the integrator about.

**Summary:** no network, no ports; writes transcripts (through the pipeline), the database, the log file and `<audio>.background.log`. **Global state:** none beyond the process-wide `ModelManager`.
