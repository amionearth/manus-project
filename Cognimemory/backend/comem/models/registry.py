"""Download, verification and installation of Liquid AI model weights.

The registry never fabricates availability: every status comes from a live Hub
call or from files that actually exist on disk.
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import time
from dataclasses import asdict
from pathlib import Path
from typing import Callable

from .specs import ALL_MODELS, ModelSpec, by_key

log = logging.getLogger(__name__)

ProgressCb = Callable[[dict], None]


class RegistryError(RuntimeError):
    pass


def default_models_dir() -> Path:
    base = os.environ.get("COGNIMEMORY_MODELS")
    if base:
        return Path(base)
    home = os.environ.get("COGNIMEMORY_HOME")
    if home:
        return Path(home) / "models"
    local = os.environ.get("LOCALAPPDATA") or str(Path.home() / ".local" / "share")
    return Path(local) / "Cognimemory" / "models"


class ModelRegistry:
    def __init__(self, models_dir: Path | None = None):
        self.dir = Path(models_dir) if models_dir else default_models_dir()
        self.dir.mkdir(parents=True, exist_ok=True)

    # -- paths -----------------------------------------------------------
    def model_dir(self, key: str) -> Path:
        return self.dir / key

    def metadata_path(self, key: str) -> Path:
        return self.model_dir(key) / "model.json"

    def is_installed(self, key: str) -> bool:
        meta = self.metadata_path(key)
        if not meta.exists():
            return False
        try:
            data = json.loads(meta.read_text(encoding="utf-8"))
        except Exception:
            return False
        return bool(data.get("files")) and all(
            (self.model_dir(key) / f).exists() for f in data["files"])

    def installed_size_mb(self, key: str) -> float:
        d = self.model_dir(key)
        if not d.exists():
            return 0.0
        return sum(p.stat().st_size for p in d.rglob("*") if p.is_file()) / 1024 ** 2

    # -- hub -------------------------------------------------------------
    def hub_info(self, spec: ModelSpec) -> dict:
        """Live availability, size and licence from the Hub (no assumptions)."""
        from huggingface_hub import HfApi

        api = HfApi()
        try:
            info = api.model_info(spec.hf_id, files_metadata=True)
        except Exception as exc:
            return {"available": False, "error": str(exc)[:300]}
        card = info.cardData or {}
        files = []
        for sib in info.siblings:
            size = sib.size or 0
            if spec.files and sib.rfilename not in spec.files:
                continue
            if sib.rfilename.endswith((".bin", ".h5", ".msgpack", ".ot", ".pt")):
                continue  # transformers-only weights; we install safetensors
            files.append({"name": sib.rfilename, "size": size})
        return {
            "available": True,
            "hf_id": spec.hf_id,
            "revision": info.sha,
            "last_modified": str(info.last_modified),
            "licence": card.get("license", "unknown"),
            "licence_name": card.get("license_name", ""),
            "licence_link": card.get("license_link", ""),
            "gated": bool(info.gated),
            "downloads": info.downloads,
            "files": files,
            "total_bytes": sum(f["size"] for f in files),
        }

    def audit(self) -> list[dict]:
        """Availability table for every catalogue entry (used by scripts/model_audit.py)."""
        rows = []
        for spec in ALL_MODELS:
            info = self.hub_info(spec)
            rows.append({"key": spec.key, "hf_id": spec.hf_id, "required": spec.required,
                         "role": spec.role, **{k: info.get(k) for k in
                         ("available", "error", "licence", "licence_name", "gated",
                          "total_bytes", "revision")}})
        return rows

    # -- download --------------------------------------------------------
    def download(self, key: str, progress: ProgressCb | None = None,
                 allow_patterns: list[str] | None = None) -> Path:
        spec = by_key(key)
        info = self.hub_info(spec)
        if not info.get("available"):
            raise RegistryError(f"{spec.hf_id} is not available: {info.get('error')}")
        target = self.model_dir(key)
        target.mkdir(parents=True, exist_ok=True)
        started = time.time()
        last = {"at": 0.0}

        from tqdm import tqdm as _tqdm

        class _Progress(_tqdm):
            """tqdm subclass that reports bytes to our callback and stays quiet."""

            def __init__(self, *a, **kw):
                kw["file"] = open(os.devnull, "w", encoding="utf-8")
                kw["disable"] = False
                super().__init__(*a, **kw)

            def update(self, n=1):
                super().update(n)
                now = time.time()
                if progress and now - last["at"] > 0.5:
                    last["at"] = now
                    progress({"phase": "download", "key": key, "file": self.desc,
                              "bytes": self.n, "total": self.total,
                              "percent": round(100 * self.n / self.total, 1) if self.total else None})

        from huggingface_hub import snapshot_download

        patterns = allow_patterns or (
            ["*.json", "*.safetensors", "*.txt", "*.model", "*.md", "*.jinja", "*.py"]
            if spec.runtime == "transformers" else ["*.gguf", "*.json", "*.md"])
        path = snapshot_download(
            repo_id=spec.hf_id,
            revision=info.get("revision"),
            local_dir=str(target),
            allow_patterns=patterns,
            tqdm_class=_Progress,
            token=os.environ.get("HF_TOKEN") or None,
        )
        files = [str(p.relative_to(target)).replace("\\", "/")
                 for p in target.rglob("*") if p.is_file() and p.name != "model.json"]
        # Write the licence next to the weights for offline compliance.
        try:
            from huggingface_hub import hf_hub_download

            for lic_name in ("LICENSE", "LICENSE.md", "LICENSE.txt"):
                try:
                    p = hf_hub_download(spec.hf_id, lic_name, local_dir=str(target),
                                        token=os.environ.get("HF_TOKEN") or None)
                    if p and Path(p).exists() and Path(p).name not in files:
                        files.append(Path(p).name)
                    break
                except Exception:
                    continue
        except Exception:
            pass
        size_mb = self.installed_size_mb(key)
        meta = {
            "key": key, "hf_id": spec.hf_id, "role": spec.role,
            "revision": info.get("revision"), "licence": info.get("licence"),
            "licence_name": info.get("licence_name"),
            "runtime": spec.runtime, "quant": spec.quant,
            "downloaded_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "seconds": round(time.time() - started, 1),
            "files": files, "size_mb": round(size_mb, 1),
            "path": str(target),
        }
        self.metadata_path(key).write_text(json.dumps(meta, indent=1), encoding="utf-8")
        if progress:
            progress({"phase": "done", "key": key, "percent": 100.0,
                      "bytes": int(size_mb * 1024 ** 2), "total": int(size_mb * 1024 ** 2)})
        log.info("installed %s (%.1f MB) from %s", key, size_mb, spec.hf_id)
        return Path(path)

    def remove(self, key: str) -> None:
        d = self.model_dir(key)
        if d.exists():
            shutil.rmtree(d)
            log.info("removed model %s", key)

    def metadata(self, key: str) -> dict:
        p = self.metadata_path(key)
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}

    def status(self, spec: ModelSpec) -> dict:
        return {
            "key": spec.key, "hf_id": spec.hf_id, "display_name": spec.display_name,
            "role": spec.role, "responsibility": spec.responsibility,
            "required": spec.required, "runtime": spec.runtime, "quant": spec.quant,
            "installed": self.is_installed(spec.key),
            "size_mb": round(self.installed_size_mb(spec.key), 1),
            "approximate_mb": spec.approximate_mb,
            "notes": spec.notes,
        }
