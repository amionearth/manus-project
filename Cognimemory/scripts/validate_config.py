"""Validate config.yaml before starting Cognimemory. Exit code 1 on any error."""
from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))

from comem.config import Config  # noqa: E402


def main() -> int:
    problems: list[str] = []
    warnings: list[str] = []

    cfg = Config.load()
    print(f"config file      : {cfg.config_path}")
    print(f"data folder      : {cfg.data_dir}")
    print(f"database         : {cfg.db_path}")
    print(f"media folder     : {cfg.get('media.root')}")

    try:
        probe = cfg.data_dir / ".write_test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
    except OSError as exc:
        problems.append(f"data folder is not writable: {exc}")

    if not cfg.db_path.exists():
        warnings.append("database does not exist yet - it will be created on first start")

    for module in ("memory_core", "voice_labeler", "face_identifier"):
        if not cfg.get(f"modules.{module}.enabled", True):
            continue
        path = cfg.path(f"modules.{module}.path")
        config = cfg.path(f"modules.{module}.config", "")
        if not path.exists():
            problems.append(f"module folder missing: {module} -> {path}")
        elif config and not Path(config).exists():
            warnings.append(f"module config missing: {module} -> {config}")

    free = 0
    try:
        import shutil

        free = shutil.disk_usage(cfg.data_dir).free // (1024 * 1024 * 1024)
        print(f"free disk space  : {free} GB")
        if free < 5:
            problems.append("less than 5 GB free disk space")
    except Exception:  # noqa: BLE001
        pass

    for message in warnings:
        print(f"[WARN] {message}")
    for message in problems:
        print(f"[ERROR] {message}")
    if problems:
        return 1
    print("configuration    : OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
