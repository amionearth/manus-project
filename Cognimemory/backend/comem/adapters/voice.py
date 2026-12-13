"""Adapter around the existing voice_labeler package (whole-file CPU pipeline)."""
from __future__ import annotations

import sys
import threading
from pathlib import Path
from typing import Any

from ..config import Config


class VoiceAdapter:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self._labeler: Any = None
        self._lock = threading.Lock()

    @property
    def module_dir(self) -> Path:
        return self.cfg.path("modules.voice_labeler.path")

    @property
    def enabled(self) -> bool:
        return bool(self.cfg.get("modules.voice_labeler.enabled", True))

    def available(self) -> bool:
        return self.enabled and (self.module_dir / "voice_labeler").is_dir()

    def _load(self) -> Any:
        with self._lock:
            if self._labeler is None:
                if not self.available():
                    raise RuntimeError(f"voice_labeler not available at {self.module_dir}")
                if str(self.module_dir) not in sys.path:
                    sys.path.insert(0, str(self.module_dir))
                from voice_labeler.pipeline import VoiceLabeler  # type: ignore

                config_path = self.cfg.path("modules.voice_labeler.config")
                self._labeler = VoiceLabeler(config_path)
            return self._labeler

    def process(self, audio_path: str | Path, captured_at: str | None = None,
                cancel_event: threading.Event | None = None,
                output_path: str | Path | None = None) -> dict[str, Any]:
        labeler = self._load()
        return labeler.process_audio(audio_path, captured_at=captured_at,
                                     output_path=output_path, cancel_event=cancel_event)

    def enroll(self, name: str, relation: str, audio_path: str | Path) -> dict[str, Any]:
        return self._load().enroll(name, relation, audio_path)

    def rename(self, person_id: str, name: str, relation: str | None = None) -> dict[str, Any]:
        return self._load().rename_person(person_id, name, relation)

    def list_people(self) -> list[dict[str, Any]]:
        return self._load().list_people()
