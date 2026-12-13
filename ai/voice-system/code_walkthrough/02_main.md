# `voice_labeler/__main__.py` (4 lines)

**Purpose:** makes `python -m voice_labeler ...` work. Python runs this file when the package is executed as a module; without it, `-m` fails with "No module named voice_labeler.__main__".

**Who calls it:** the user's terminal, `tests/smoke_cli.py:24` (through `subprocess`), and `voice_labeler/cli.py:52` when it re-launches itself in the background.

```
1  import sys
2
3  from .cli import main
4
5  if __name__ == "__main__":
6      sys.exit(main())
```

- Line 1: `sys` is only needed for `sys.exit`.
- Line 3: imports the CLI entry point. This import pulls in `pipeline`, which pulls in `numpy` — but still no torch until a model is used.
- Line 5: the standard guard. It is always true when run with `-m`, and it keeps the file harmless if someone imports it by accident.
- Line 6: `main()` returns an integer exit code (0 ok, 1 error, 130 cancelled — see `cli.py:188-197`) and `sys.exit` turns it into the process exit code. This is what `smoke_cli.py` checks for the cancellation test.

**Side effects:** starts the logging setup and opens the database, because `main()` builds a `VoiceLabeler` for whichever subcommand was asked for. **Edge cases:** none here; argument errors are handled by `argparse` inside `cli.build_parser()`, which exits with code 2 and prints usage.
