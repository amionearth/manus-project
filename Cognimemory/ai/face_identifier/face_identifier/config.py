from __future__ import annotations

from pathlib import Path
from typing import Any
import yaml


def load_config(config_path: str | Path | None = None) -> tuple[dict[str, Any], Path]:
    """Load config.yaml and return settings plus its root directory."""
    path = Path(config_path).expanduser().resolve() if config_path else Path(__file__).resolve().parents[1] / "config.yaml"
    if not path.is_file():
        raise FileNotFoundError(f"Config file not found: {path}")
    with path.open("r", encoding="utf-8") as handle:
        config = yaml.safe_load(handle) or {}
    if not isinstance(config, dict):
        raise ValueError("config.yaml must contain a YAML mapping")
    return config, path.parent


def resolve_path(root: Path, configured: str | Path) -> Path:
    """Resolve a configured path without assuming POSIX separators."""
    value = Path(configured).expanduser()
    return value.resolve() if value.is_absolute() else (root / value).resolve()
