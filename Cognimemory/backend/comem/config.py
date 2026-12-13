from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import yaml


class Config:
    """Loads config.yaml and resolves every path relative to the project folder."""

    def __init__(self, data: dict[str, Any], root: Path):
        self.data = data
        self.root = root
        self.data_dir = self.path("app.data_dir", "data")
        self.data_dir.mkdir(parents=True, exist_ok=True)

    @classmethod
    def load(cls, path: str | Path | None = None) -> "Config":
        # Repository layout: <root>/backend/comem/config.py -> <root>/config.yaml
        default_cfg = Path(__file__).resolve().parents[2] / "config.yaml"
        p = Path(path or os.environ.get("COMEM_CONFIG") or default_cfg)
        p = p.resolve()
        with open(p, encoding="utf-8") as fh:
            data = yaml.safe_load(fh) or {}
        cfg = cls(data, p.parent)
        cfg.config_path = p
        return cfg

    def get(self, dotted: str, default: Any = None) -> Any:
        cur: Any = self.data
        for part in dotted.split("."):
            if not isinstance(cur, dict) or part not in cur:
                return default
            cur = cur[part]
        return cur

    def path(self, dotted: str, default: str | None = None) -> Path:
        value = self.get(dotted, default)
        if value is None:
            raise KeyError(f"config key not found: {dotted}")
        raw = str(value)
        if dotted == "app.data_dir" and os.environ.get("COMEM_DATA_DIR"):
            raw = os.environ["COMEM_DATA_DIR"]
        raw = os.path.expandvars(raw)  # %LOCALAPPDATA%\Cognimemory\data on Windows
        p = Path(raw)
        return p if p.is_absolute() else (self.root / p).resolve()

    @property
    def db_path(self) -> Path:
        return self.path("database.path")

    @property
    def media_root(self) -> Path:
        p = self.path("media.root")
        p.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def timezone_name(self) -> str:
        return str(self.get("app.timezone", "Asia/Kolkata"))

    @property
    def server(self) -> dict[str, Any]:
        return dict(self.get("server", {}))
