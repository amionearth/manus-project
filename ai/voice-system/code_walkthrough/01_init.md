# `voice_labeler/__init__.py` (5 lines)

**Purpose:** marks the folder as a Python package and decides what `from voice_labeler import ...` gives you. Nothing else lives here.

**Who calls it:** Python itself, on any `import voice_labeler`; also `voice_labeler/cli.py:19` and every test and script.

**Imports:** none of its own — it re-exports from `.config` and `.pipeline`.

```
1  """voice_labeler — offline speaker-labelled transcription for the memory aid."""
2  from .config import Config
3  from .pipeline import CancelledError, StageError, VERSION, VoiceLabeler
4
5  __all__ = ["VoiceLabeler", "Config", "CancelledError", "StageError", "VERSION"]
6  __version__ = VERSION
```

- Line 1: the package docstring, used by `help(voice_labeler)`.
- Line 2: makes `Config` reachable as `voice_labeler.Config`.
- Line 3: makes the main class and the two exception types reachable from the package root. **Side effect:** importing the package therefore imports `pipeline`, which imports `numpy` and the module's own helpers, but **not** torch or pyannote — those are imported lazily inside `ModelManager` when a model is actually loaded. This is why the unit tests run in about a second.
- Line 5: `__all__` lists the public names, so `from voice_labeler import *` only gives those five.
- Line 6: `__version__ = VERSION` ties the package version to the single constant in `pipeline.py:40`, so there is one place to change it.

**Edge cases:** none — there is no logic. **Fragile parts:** none, but note that because `pipeline` is imported here, a broken import anywhere in the pipeline chain breaks `import voice_labeler` itself.
