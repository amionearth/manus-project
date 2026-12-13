# `voice_labeler/config.py` (129 lines)

**Purpose:** loads `config.yaml`, merges it over built-in defaults, and gives the rest of the module a single object with dotted access (`cfg.get("matching.identified_threshold")`) and path resolution relative to the config file.

**Imports and why:**
- `copy` — `deepcopy` so that merging never mutates the module-level `DEFAULTS`.
- `os` — reading the `VOICE_LABELER_CONFIG` environment variable.
- `pathlib.Path` — all file paths.
- `typing.Any` — the values in the config dict can be of any type.
- `yaml` (PyYAML) — reads and writes `config.yaml`.

**Who calls it:** `pipeline.py:84` (`Config.load`), `cli.py` indirectly, `tests/test_unit.py`, `tests/run_eval.py:132`, `tests/test_integration.py:25`, and the scripts.

## The defaults (lines 16–65)

```
16  DEFAULTS: dict[str, Any] = {
17      "diarization": {
18          "model": "pyannote/speaker-diarization-community-1",
19          "use_exclusive": True,
...
29          "max_speakers_auto": 4,
30      },
31      "embedding": { ... },
37      "stt": { "model": "small", "device": "cpu", "compute_type": "int8", "beam_size": 5, ... },
48      "vad": { "threshold": 0.5, ... },
55      "matching": {
56          "identified_threshold": 0.70,
57          "uncertain_threshold": 0.50,
58          "min_speech_s": 3.0,
59          "unknown_reuse_threshold": 0.80,
60      },
61      "adaptive_voiceprint": {"enabled": False, "min_score": 0.90, "max_prints_per_person": 5},
62      "utterances": {"max_gap_s": 0.60, "break_on_sentence_end": True, "overlap_min_s": 0.30},
63      "storage": {"db_path": "voice_labeler.db", "output_dir": "outputs"},
64      "logging": {"level": "INFO", "file": "voice_labeler.log"},
65  }
```

A plain nested dict of every setting, grouped by stage. It is the **fallback** only: anything present in `config.yaml` wins. **Note (issue I-1 in MODULE_DOCS section 15):** lines 56–59 disagree with the calibrated `config.yaml` (0.42 / 0.30 / 0.45). If the YAML file is missing, the module would behave much more strictly than measured.

## `_deep_merge(base, override)` (lines 68–75)

```
68  def _deep_merge(base: dict, override: dict) -> dict:
69      out = copy.deepcopy(base)
70      for key, value in (override or {}).items():
71          if isinstance(value, dict) and isinstance(out.get(key), dict):
72              out[key] = _deep_merge(out[key], value)
73          else:
74              out[key] = value
75      return out
```

- Line 69: copies the defaults, so the global `DEFAULTS` is never modified.
- Line 70: `or {}` makes a `None` override (an empty YAML file) safe.
- Lines 71–72: if both sides are dicts, recurse — so a YAML file that sets only `matching.identified_threshold` keeps all the other `matching` keys from the defaults.
- Lines 73–74: otherwise the override replaces the value outright. A YAML `null` therefore **sets** the value to `None`, which is how `clustering_threshold: null` is meant to be read.

**Edge cases it does not handle:** a YAML file with a key of the wrong type (e.g. `matching: 5`) would replace the whole group with `5`, and every later `cfg.get("matching.x")` would return the default `None`. Nothing validates types.

## `default_config_path()` (lines 78–82)

```
78  def default_config_path() -> Path:
79      env = os.environ.get("VOICE_LABELER_CONFIG")
80      if env:
81          return Path(env).expanduser().resolve()
82      return (Path(__file__).resolve().parent.parent / "config.yaml").resolve()
```

- Line 79–81: an environment variable wins, so a deployment can point at a different file without code changes.
- Line 82: otherwise `voice_labeler/config.py` → parent (`voice_labeler`) → parent (`voice-system`) → `config.yaml`. This means the module always finds the YAML **next to the package**, no matter what the current working directory is.

## `class Config` (lines 85–128)

```
85  class Config:
86      """Dict-like config with dotted access: cfg.get("matching.identified_threshold")."""
87
88      def __init__(self, data: dict[str, Any], base_dir: Path):
89          self.data = data
90          self.base_dir = base_dir
```

- Line 89: `data` is the fully merged dict. Code that needs a whole group (for example `pipeline.py:126`: `self.cfg.data["vad"]`) reads it directly.
- Line 90: `base_dir` is the folder of the config file; every relative path in the file is resolved against it.

### `Config.load(cls, path=None)` (lines 92–99)

```
92      @classmethod
93      def load(cls, path: str | Path | None = None) -> "Config":
94          cfg_path = Path(path).expanduser().resolve() if path else default_config_path()
95          raw: dict[str, Any] = {}
96          if cfg_path.exists():
97              with open(cfg_path, "r", encoding="utf-8") as fh:
98                  raw = yaml.safe_load(fh) or {}
99          return cls(_deep_merge(DEFAULTS, raw), cfg_path.parent)
```

- Line 94: `expanduser()` allows `~` paths; `resolve()` makes the path absolute, which is what makes `base_dir` trustworthy.
- Lines 96–98: **a missing config file is not an error** — you silently get the defaults. This is convenient for tests but hides typos in a path (issue I-1).
- Line 99: `base_dir` is the config file's folder, even when the file does not exist (then it is the folder it *would* have been in).

### `get(dotted, default=None)` (lines 101–107)

```
101      def get(self, dotted: str, default: Any = None) -> Any:
102          node: Any = self.data
103          for part in dotted.split("."):
104              if not isinstance(node, dict) or part not in node:
105                  return default
106              node = node[part]
107          return node
```

Walks the dict one dot-separated part at a time and returns `default` as soon as a part is missing or the node is not a dict. That single behaviour is why every call site can say `cfg.get("stt.beam_size", 5)` without worrying about a malformed config. Note that a value explicitly set to `null` returns `None`, **not** the default — call sites that want a fallback for `None` check it themselves (for example `pipeline.py:328`).

### `set(dotted, value)` (lines 109–114)

```
109      def set(self, dotted: str, value: Any) -> None:
110          parts = dotted.split(".")
111          node = self.data
112          for part in parts[:-1]:
113              node = node.setdefault(part, {})
114          node[parts[-1]] = value
```

Creates intermediate dicts as needed and assigns the last part. Used by the tests to force thresholds, and by `run_eval.py` to point at a throwaway database. **It only changes the in-memory copy** — nothing is written to disk unless `save()` is called.

### `path(dotted)` (lines 116–122)

```
116      def path(self, dotted: str) -> Path:
117          """Resolve a path-valued setting relative to the config file directory."""
118          value = self.get(dotted)
119          if value is None:
120              raise KeyError(f"config value {dotted!r} is not set")
121          p = Path(value)
122          return p if p.is_absolute() else (self.base_dir / p).resolve()
```

- Line 118: reads the raw string.
- Lines 119–120: a missing value is a programming error, so it raises instead of guessing.
- Lines 121–122: absolute paths pass through; relative ones are joined onto the config folder. This is what lets `storage.db_path: voice_labeler.db` mean "next to the config file" from any working directory. **Sharp edge (issue I-12):** if a caller `set()`s a relative path and then `save()`s the config somewhere else, the meaning of the path changes silently — I hit exactly this while writing section 3.7 of MODULE_DOCS.

### `save(path=None)` (lines 124–128)

```
124      def save(self, path: str | Path | None = None) -> Path:
125          out = Path(path).resolve() if path else (self.base_dir / "config.yaml")
126          with open(out, "w", encoding="utf-8") as fh:
127              yaml.safe_dump(self.data, fh, sort_keys=False, allow_unicode=True)
128          return out
```

- Line 125: defaults to overwriting the file this config came from. Note `Path(path).resolve()` **without** `expanduser`, unlike `load`.
- Line 127: `sort_keys=False` keeps the section order readable; `allow_unicode=True` lets names with accents survive.
- **Bug (issue I-6):** there is no `out.parent.mkdir(...)`, so saving into a folder that does not exist raises `FileNotFoundError`. I hit this when creating the demo config for MODULE_DOCS section 3.7.

**Summary of what this file writes:** only `save()`, and only the config file. **What it reads:** `config.yaml` and one environment variable. **Exceptions it can raise:** `FileNotFoundError` (save into a missing folder), `yaml.YAMLError` (malformed YAML — not caught, so it propagates to the CLI's generic handler), `KeyError` from `path()`.
