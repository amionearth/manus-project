"""Adapter around the existing memory_core package (MAESM-inspired episodic store)."""
from __future__ import annotations

import sys
import threading
from pathlib import Path
from typing import Any

from ..config import Config


class MemoryAdapter:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self._core: Any = None
        self._lock = threading.Lock()

    @property
    def module_dir(self) -> Path:
        return self.cfg.path("modules.memory_core.path")

    @property
    def enabled(self) -> bool:
        return bool(self.cfg.get("modules.memory_core.enabled", True))

    def available(self) -> bool:
        return self.enabled and (self.module_dir / "memory_core").is_dir()

    def _load(self) -> Any:
        with self._lock:
            if self._core is None:
                if not self.available():
                    raise RuntimeError(f"memory_core not available at {self.module_dir}")
                if str(self.module_dir) not in sys.path:
                    sys.path.insert(0, str(self.module_dir))
                from memory_core import MemoryCore  # type: ignore

                self._core = MemoryCore(self.cfg.path("modules.memory_core.config"),
                                        database_path=self.cfg.path("modules.memory_core.database"))
            return self._core

    def ingest_voice(self, payload: dict[str, Any]) -> str:
        return self._load().ingest_voice(payload)

    def ingest_text(self, payload: dict[str, Any]) -> str:
        return self._load().ingest_text(payload)

    def ingest_face(self, payload: dict[str, Any]) -> str:
        return self._load().ingest_face(payload)

    def ingest_photo(self, payload: dict[str, Any]) -> str:
        return self._load().ingest_photo(payload)

    def query(self, text: str, now: str | None = None) -> dict[str, Any]:
        return self._load().query(text, now=now)

    def run_background(self, budget_seconds: float = 2.0) -> dict[str, Any]:
        return self._load().run_background(budget_seconds)

    def delete_person(self, person_id: str) -> dict[str, Any]:
        return self._load().delete_person(person_id)

    def close(self) -> None:
        if self._core is not None:
            try:
                self._core.close()
            finally:
                self._core = None
