"""Adapter around the existing face_identifier package (YuNet + SFace, CPU)."""
from __future__ import annotations

import sys
import threading
from pathlib import Path
from typing import Any

from ..config import Config


class FaceAdapter:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self._identifier: Any = None
        self._lock = threading.Lock()

    @property
    def module_dir(self) -> Path:
        return self.cfg.path("modules.face_identifier.path")

    @property
    def enabled(self) -> bool:
        return bool(self.cfg.get("modules.face_identifier.enabled", True))

    def available(self) -> bool:
        models = self.module_dir / "models"
        return self.enabled and (self.module_dir / "face_identifier").is_dir() and models.is_dir()

    def _load(self) -> Any:
        with self._lock:
            if self._identifier is None:
                if not self.available():
                    raise RuntimeError(f"face_identifier not available at {self.module_dir}")
                if str(self.module_dir) not in sys.path:
                    sys.path.insert(0, str(self.module_dir))
                from face_identifier.core import FaceIdentifier  # type: ignore

                self._identifier = FaceIdentifier(self.cfg.path("modules.face_identifier.config"))
            return self._identifier

    def identify(self, image_path: str | Path, captured_at: str | None = None) -> dict[str, Any]:
        return self._load().identify(str(image_path), captured_at=captured_at)

    def enroll(self, image_path: str | Path, name: str, relation: str = "") -> dict[str, Any]:
        return self._load().enroll_image(str(image_path), name, relation)

    def close(self) -> None:
        if self._identifier is not None:
            try:
                self._identifier.close()
            finally:
                self._identifier = None
