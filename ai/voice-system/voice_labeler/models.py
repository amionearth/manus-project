"""Loads every heavy model once and reuses it.

All three models (diarization pipeline, speaker-embedding model, Whisper) are
created lazily on first use and cached for the lifetime of the process. The
Hugging Face token is read from the HF_TOKEN (or HUGGING_FACE_HUB_TOKEN)
environment variable and is only needed for the one-time download.
"""
from __future__ import annotations

import logging
import os
import threading
import time
from typing import Any

log = logging.getLogger("voice_labeler.models")


def hf_token() -> str | None:
    for key in ("HF_TOKEN", "HUGGING_FACE_HUB_TOKEN", "HUGGINGFACE_TOKEN"):
        value = os.environ.get(key)
        if value and value.strip():
            return value.strip()
    return None


class ModelManager:
    """Thread-safe, lazy holder of the three models."""

    _instance: "ModelManager | None" = None
    _instance_lock = threading.Lock()

    def __init__(self, cfg: Any):
        self.cfg = cfg
        self._lock = threading.RLock()
        self._pipeline = None
        self._embedding = None
        self._whisper = None
        self.embedding_model_name: str | None = None
        self.load_times: dict[str, float] = {}

    @classmethod
    def get(cls, cfg: Any) -> "ModelManager":
        with cls._instance_lock:
            if cls._instance is None:
                cls._instance = cls(cfg)
            return cls._instance

    # ------------------------------------------------------------- diarization
    def pipeline(self):
        with self._lock:
            if self._pipeline is None:
                t0 = time.perf_counter()
                from pyannote.audio import Pipeline

                name = self.cfg.get("diarization.model")
                token = hf_token()
                kwargs: dict[str, Any] = {}
                if token:
                    kwargs["token"] = token
                log.info("loading diarization pipeline %s", name)
                pipe = Pipeline.from_pretrained(name, **kwargs)
                # optional overrides of the pipeline's own parameters
                overrides: dict[str, dict] = {}
                if self.cfg.get("diarization.clustering_threshold") is not None:
                    overrides.setdefault("clustering", {})["threshold"] = float(
                        self.cfg.get("diarization.clustering_threshold")
                    )
                if self.cfg.get("diarization.min_duration_off") is not None:
                    overrides.setdefault("segmentation", {})["min_duration_off"] = float(
                        self.cfg.get("diarization.min_duration_off")
                    )
                if overrides:
                    log.info("diarization parameter overrides: %s", overrides)
                    pipe.instantiate(overrides)
                device = self.cfg.get("diarization.device", "cpu")
                if device != "cpu":
                    import torch

                    pipe.to(torch.device(device))
                self._pipeline = pipe
                self.load_times["diarization"] = time.perf_counter() - t0
                log.info("diarization pipeline ready in %.1fs", self.load_times["diarization"])
            return self._pipeline

    # ---------------------------------------------------------------- embedding
    def embedding_inference(self):
        with self._lock:
            if self._embedding is None:
                import torch
                from pyannote.audio import Inference, Model

                t0 = time.perf_counter()
                token = hf_token()
                primary = self.cfg.get("embedding.model")
                fallback = self.cfg.get("embedding.fallback_model", "pyannote/embedding")
                model = None
                for name in (primary, fallback):
                    try:
                        log.info("loading speaker-embedding model %s", name)
                        model = Model.from_pretrained(name, token=token) if token else Model.from_pretrained(name)
                        self.embedding_model_name = name
                        break
                    except Exception as exc:  # noqa: BLE001
                        log.warning("embedding model %s failed to load: %s", name, exc)
                if model is None:
                    raise RuntimeError("no speaker-embedding model could be loaded")
                device = torch.device(self.cfg.get("embedding.device", "cpu"))
                self._embedding = Inference(model, window="whole", device=device)
                self.load_times["embedding"] = time.perf_counter() - t0
                log.info(
                    "embedding model %s ready in %.1fs",
                    self.embedding_model_name,
                    self.load_times["embedding"],
                )
            return self._embedding

    # ------------------------------------------------------------------ whisper
    def whisper(self):
        with self._lock:
            if self._whisper is None:
                from faster_whisper import WhisperModel

                t0 = time.perf_counter()
                name = self.cfg.get("stt.model")
                log.info("loading faster-whisper model %s", name)
                kwargs: dict[str, Any] = {
                    "device": self.cfg.get("stt.device", "cpu"),
                    "compute_type": self.cfg.get("stt.compute_type", "int8"),
                }
                download_root = self.cfg.get("stt.download_root")
                if download_root:
                    kwargs["download_root"] = download_root
                self._whisper = WhisperModel(name, **kwargs)
                self.load_times["whisper"] = time.perf_counter() - t0
                log.info("whisper %s ready in %.1fs", name, self.load_times["whisper"])
            return self._whisper

    def preload(self) -> dict[str, float]:
        self.pipeline()
        self.embedding_inference()
        self.whisper()
        return dict(self.load_times)

    def release(self) -> None:
        with self._lock:
            self._pipeline = None
            self._embedding = None
            self._whisper = None
            try:
                import gc

                import torch

                gc.collect()
                torch.cuda.empty_cache() if torch.cuda.is_available() else None
            except Exception:  # noqa: BLE001
                pass
