from __future__ import annotations

from pathlib import Path

import pytest
import yaml


def write_config(tmp_path: Path, *, enable_modules: bool = False, **overrides) -> Path:
    root = Path(__file__).resolve().parent.parent
    cfg = {
        "app": {"name": "COMEM", "timezone": "Asia/Kolkata", "data_dir": str(tmp_path / "data")},
        "database": {"path": str(tmp_path / "data" / "comem.db")},
        "media": {"root": str(tmp_path / "data" / "media"), "max_upload_mb": 50},
        "server": {"host": "127.0.0.1", "port": 0, "session_hours": 12},
        "modules": {
            "memory_core": {"path": str(root.parent / "ai" / "memory_core" / "memory_core"),
                            "config": str(root.parent / "ai" / "memory_core" / "memory_core" / "config.yaml"),
                            "database": str(tmp_path / "data" / "memory_core.sqlite3"),
                            "enabled": enable_modules},
            "voice_labeler": {"path": str(root.parent / "ai" / "voice-system"),
                              "config": str(root.parent / "ai" / "voice-system" / "tests" / "eval_config.yaml"),
                              "enabled": enable_modules},
            "face_identifier": {"path": str(root.parent / "ai" / "face_identifier"),
                                "config": str(root.parent / "ai" / "face_identifier" / "config.yaml"),
                                "enabled": enable_modules},
        },
        "scheduler": {"workers": 1, "poll_seconds": 0.05, "lease_seconds": 30, "max_attempts": 2},
        "reminders": {"tick_seconds": 1, "default_timezone": "Asia/Kolkata",
                      "missed_grace_minutes": 720, "notify_channel": "auto"},
        "privacy": {"encrypt_at_rest": False, "retention_days": 0, "log_transcript_content": False},
        "capture": {"event_window_minutes": 10},
    }
    cfg.update(overrides)
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump(cfg), encoding="utf-8")
    return path


@pytest.fixture()
def svc(tmp_path):
    from comem.service import ComemService

    service = ComemService(write_config(tmp_path), start_background=False)
    yield service
    service.stop()


@pytest.fixture()
def cfg_path(tmp_path):
    return write_config(tmp_path)

