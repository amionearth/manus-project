"""Configuration loading for voice_labeler.

All tunables live in config.yaml next to the module (or a path given by the
VOICE_LABELER_CONFIG environment variable). Paths in the file are resolved
relative to the config file's directory, so the module can run from anywhere.
"""
from __future__ import annotations

import copy
import os
from pathlib import Path
from typing import Any

import yaml

DEFAULTS: dict[str, Any] = {
    "diarization": {
        "model": "pyannote/speaker-diarization-community-1",
        "use_exclusive": True,
        "device": "cpu",
        "min_speakers": None,
        "max_speakers": None,
        "clustering_threshold": None,
        "min_duration_off": None,
        "split_single_speaker": True,
        "split_similarity_threshold": 0.30,
        "split_min_turn_s": 0.8,
        "split_min_cluster_speech_s": 2.0,
        "max_speakers_auto": 4,
    },
    "embedding": {
        "model": "pyannote/wespeaker-voxceleb-resnet34-LM",
        "fallback_model": "pyannote/embedding",
        "device": "cpu",
        "min_segment_s": 0.25,
    },
    "stt": {
        "model": "small",
        "device": "cpu",
        "compute_type": "int8",
        "beam_size": 5,
        "language": None,
        "word_timestamps": True,
        "vad_filter": False,
        "condition_on_previous_text": False,
        "download_root": None,
    },
    "vad": {
        "threshold": 0.5,
        "min_speech_duration_ms": 250,
        "min_silence_duration_ms": 500,
        "max_speech_duration_s": 20,
        "speech_pad_ms": 100,
    },
    "matching": {
        "identified_threshold": 0.70,
        "uncertain_threshold": 0.50,
        "min_speech_s": 3.0,
        "unknown_reuse_threshold": 0.80,
    },
    "adaptive_voiceprint": {"enabled": False, "min_score": 0.90, "max_prints_per_person": 5},
    "utterances": {"max_gap_s": 0.60, "break_on_sentence_end": True, "overlap_min_s": 0.30},
    "storage": {"db_path": "voice_labeler.db", "output_dir": "outputs"},
    "logging": {"level": "INFO", "file": "voice_labeler.log"},
}


def _deep_merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = value
    return out


def default_config_path() -> Path:
    env = os.environ.get("VOICE_LABELER_CONFIG")
    if env:
        return Path(env).expanduser().resolve()
    return (Path(__file__).resolve().parent.parent / "config.yaml").resolve()


class Config:
    """Dict-like config with dotted access: cfg.get("matching.identified_threshold")."""

    def __init__(self, data: dict[str, Any], base_dir: Path):
        self.data = data
        self.base_dir = base_dir

    @classmethod
    def load(cls, path: str | Path | None = None) -> "Config":
        cfg_path = Path(path).expanduser().resolve() if path else default_config_path()
        raw: dict[str, Any] = {}
        if cfg_path.exists():
            with open(cfg_path, "r", encoding="utf-8") as fh:
                raw = yaml.safe_load(fh) or {}
        return cls(_deep_merge(DEFAULTS, raw), cfg_path.parent)

    def get(self, dotted: str, default: Any = None) -> Any:
        node: Any = self.data
        for part in dotted.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return node

    def set(self, dotted: str, value: Any) -> None:
        parts = dotted.split(".")
        node = self.data
        for part in parts[:-1]:
            node = node.setdefault(part, {})
        node[parts[-1]] = value

    def path(self, dotted: str) -> Path:
        """Resolve a path-valued setting relative to the config file directory."""
        value = self.get(dotted)
        if value is None:
            raise KeyError(f"config value {dotted!r} is not set")
        p = Path(value)
        return p if p.is_absolute() else (self.base_dir / p).resolve()

    def save(self, path: str | Path | None = None) -> Path:
        out = Path(path).resolve() if path else (self.base_dir / "config.yaml")
        with open(out, "w", encoding="utf-8") as fh:
            yaml.safe_dump(self.data, fh, sort_keys=False, allow_unicode=True)
        return out
