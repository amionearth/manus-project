"""Model Manager: loading policy, priority scheduling and metrics.

One inference thread serves every model, so a patient question never waits
behind a background summarisation or photo job: the queue is ordered by the
priority list from the product specification, and a running background
generation is cancelled when an interactive request arrives.

Every number exposed by status() is measured (psutil RSS, torch VRAM,
wall-clock timings) or read from the installed model metadata.  Nothing is
fabricated; if a model is missing or fails, the error is reported.
"""
from __future__ import annotations

import logging
import os
import queue
import threading
import time
from concurrent.futures import Future
from dataclasses import dataclass, field
from enum import IntEnum

from . import hardware as hw
from .backends import BackendError, CancelledError, LlamaCppBackend, TransformersBackend
from .registry import ModelRegistry, RegistryError
from .specs import ALL_MODELS, ModelSpec, by_key

log = logging.getLogger(__name__)


class Priority(IntEnum):
    LIVE_QUESTION = 0
    LIVE_CAMERA = 1
    REMINDER_SAFETY = 2
    LIVE_FAMILY = 3
    CAPTURE = 4
    TRANSCRIBE = 5
    PHOTO_UNDERSTANDING = 6
    EVENT_MEMORY = 7
    CONSOLIDATION = 8
    DAILY = 9


INTERACTIVE = {Priority.LIVE_QUESTION, Priority.LIVE_CAMERA, Priority.REMINDER_SAFETY,
               Priority.LIVE_FAMILY}


@dataclass
class _Request:
    priority: int
    seq: int
    key: str
    fn: object
    future: Future
    cancel: threading.Event = field(default_factory=threading.Event)
    created: float = field(default_factory=time.time)

    def __lt__(self, other):
        return (self.priority, self.seq) < (other.priority, other.seq)


@dataclass
class _Loaded:
    spec: ModelSpec
    backend: object
    loaded_at: float
    ram_mb: float = 0.0
    vram_mb: float = 0.0
    last_used: float = 0.0
    current_task: str | None = None
    last_ms: float | None = None
    last_error: str | None = None
    requests: int = 0
    tokens: int = 0
    load_seconds: float = 0.0


def _rss_mb() -> float:
    try:
        import psutil

        return psutil.Process(os.getpid()).memory_info().rss / 1024 ** 2
    except Exception:
        return 0.0


def _vram_mb() -> float:
    try:
        import torch

        if torch.cuda.is_available():
            return torch.cuda.memory_allocated() / 1024 ** 2
    except Exception:
        pass
    return 0.0


class ModelManager:
    def __init__(self, registry: ModelRegistry | None = None,
                 profile: hw.HardwareProfile | None = None):
        self.registry = registry or ModelRegistry()
        self.profile = profile or hw.detect()
        self._lock = threading.RLock()
        self._loaded: dict[str, _Loaded] = {}
        self._queue: queue.PriorityQueue[_Request] = queue.PriorityQueue()
        self._seq = 0
        self._running: _Request | None = None
        self._interactive_waiting = 0
        self._worker = threading.Thread(target=self._work, name="model-manager", daemon=True)
        self._worker.start()
        self._last_interactive_end = 0.0
        self._download_approvals: set[str] = set()

    # -- downloads -------------------------------------------------------
    def approve_download(self, key: str) -> None:
        self._download_approvals.add(key)

    def download(self, key: str, progress=None) -> str:
        if key not in self._download_approvals:
            raise PermissionError(f"download of {key} requires explicit user approval")
        self.registry.download(key, progress)
        return str(self.registry.model_dir(key))

    def install_status(self) -> list[dict]:
        return [self.registry.status(spec) for spec in ALL_MODELS]

    # -- load policy -----------------------------------------------------
    def _loaded_mb(self) -> float:
        return sum(m.ram_mb for m in self._loaded.values())

    def _evict_lru(self, keep: str | None = None, only_optional: bool = False) -> str | None:
        candidates = [m for m in self._loaded.values()
                      if m.spec.key != keep and (not only_optional or not m.spec.required)]
        if not candidates:
            return None
        victim = min(candidates, key=lambda m: m.last_used or m.loaded_at)
        log.info("evicting %s to make room", victim.spec.key)
        self._unload_locked(victim.spec.key)
        return victim.spec.key

    def load(self, key: str, reason: str = "manual") -> dict:
        spec = by_key(key)
        with self._lock:
            if key in self._loaded:
                self._loaded[key].last_used = time.time()
                return {"key": key, "loaded": True, "reused": True}
            if not self.registry.is_installed(key):
                raise RegistryError(f"{spec.hf_id} is not installed; download it first")
            if not hw.can_hold(spec.approximate_mb, self.profile, self._loaded_mb()):
                raise BackendError(
                    f"not enough memory to load {spec.display_name}: needs "
                    f"~{spec.approximate_mb} MB, {self.profile.ram_available_gb} GB available")
            while len(self._loaded) >= self.profile.max_loaded_models:
                if not self._evict_lru(keep=key):
                    break
            self._check_pressure()
            runtime = spec.runtime
            path = str(self.registry.model_dir(key))
            if runtime == "llama_cpp":
                if spec.files:
                    path = str(self.registry.model_dir(key) / spec.files[0])
                backend = LlamaCppBackend(spec, path, "cpu")
            else:
                backend = TransformersBackend(spec, path, "cpu")
            before = _rss_mb()
            backend.load()
            item = _Loaded(spec=spec, backend=backend, loaded_at=time.time(),
                           ram_mb=max(0.0, _rss_mb() - before),
                           vram_mb=_vram_mb(), load_seconds=getattr(backend, "load_seconds", 0.0),
                           current_task=reason)
            self._loaded[key] = item
            return {"key": key, "loaded": True, "reused": False,
                    "load_seconds": item.load_seconds, "ram_mb": round(item.ram_mb)}

    def unload(self, key: str) -> None:
        with self._lock:
            self._unload_locked(key)

    def _unload_locked(self, key: str) -> None:
        item = self._loaded.pop(key, None)
        if item:
            try:
                item.backend.unload()
            except Exception:
                log.exception("unload failed for %s", key)

    def unload_all(self) -> None:
        with self._lock:
            for key in list(self._loaded):
                self._unload_locked(key)

    def _check_pressure(self) -> None:
        try:
            import psutil

            pct = psutil.virtual_memory().percent
        except Exception:
            return
        if pct > 90:
            # Optional models go first; then a non-main required model. The main
            # brain stays resident while resources permit (spec section E), and
            # is only dropped above 97% where Windows is already thrashing.
            if self._evict_lru(only_optional=True) is None:
                victim = self._evict_lru(keep="brain")
                if victim is None and pct > 97:
                    victim = self._evict_lru()
                if victim:
                    log.warning("memory pressure %.0f%%: unloaded %s", pct, victim)

    # -- scheduling ------------------------------------------------------
    def submit(self, key: str, fn, priority: int = Priority.EVENT_MEMORY,
               cancel: threading.Event | None = None) -> Future:
        future: Future = Future()
        with self._lock:
            self._seq += 1
            req = _Request(int(priority), self._seq, key, fn, future,
                           cancel or threading.Event())
            if int(priority) in {int(p) for p in INTERACTIVE}:
                self._interactive_waiting += 1
                self._pause_background(True)
                if (self._running is not None
                        and self._running.priority >= int(Priority.CAPTURE)):
                    self._running.cancel.set()
            self._queue.put(req)
        return future

    def _pause_background(self, paused: bool) -> None:
        try:
            from comem import jobs

            jobs.BACKGROUND_PAUSED = paused
        except Exception:
            pass

    def _work(self) -> None:
        while True:
            req = self._queue.get()
            if req.future.cancelled() or req.cancel.is_set():
                req.future.cancel()
                self._finish_interactive(req)
                continue
            self._running = req
            started = time.time()
            try:
                self.load(req.key, reason=f"request p{req.priority}")
                item = self._loaded[req.key]
                item.current_task = f"p{req.priority} inference"
                item.last_used = time.time()
                result = req.fn(item.backend, req.cancel)
                item.requests += 1
                item.last_ms = round((time.time() - started) * 1000, 1)
                item.last_error = None
                if hasattr(result, "output_tokens"):
                    item.tokens += int(result.output_tokens or 0)
                req.future.set_result(result)
            except CancelledError as exc:
                item = self._loaded.get(req.key)
                if item:
                    item.last_error = "cancelled"
                    item.current_task = None
                req.future.set_exception(exc)
            except Exception as exc:
                log.exception("model request failed (%s)", req.key)
                item = self._loaded.get(req.key)
                if item:
                    item.last_error = str(exc)[:300]
                    item.current_task = None
                req.future.set_exception(exc)
            finally:
                item = self._loaded.get(req.key)
                if item:
                    item.current_task = None
                self._running = None
                self._finish_interactive(req)
                self._check_pressure()

    def _finish_interactive(self, req: _Request) -> None:
        if req.priority in {int(p) for p in INTERACTIVE}:
            with self._lock:
                self._interactive_waiting = max(0, self._interactive_waiting - 1)
                if self._interactive_waiting == 0:
                    self._last_interactive_end = time.time()
                    # Resume background work once the queue has no interactive work.
                    if not any(q.priority in {int(p) for p in INTERACTIVE}
                               for q in list(self._queue.queue)):
                        self._pause_background(False)

    # -- high level helpers ---------------------------------------------
    def ask(self, question: str, context: str = "", priority: int = Priority.LIVE_QUESTION,
            max_new_tokens: int = 220) -> dict:
        system = (
            "You are Cognimemory, a local memory companion for an older adult. "
            "Answer only from the supplied memory context. If the context does not "
            "contain the answer, say clearly that you do not have that memory. "
            "Keep answers short, calm and concrete. Never invent names or events.")
        messages = [{"role": "system", "content": system},
                    {"role": "user", "content": f"Memory context:\n{context or '(none)'}\n\nQuestion: {question}"}]
        # Under heavy memory pressure a generation can stop before its first
        # token (observed once in the full benchmark); retry once and report it.
        result = None
        for attempt in (1, 2):
            future = self.submit("brain", lambda b, c: b.chat(
                messages, max_new_tokens=max_new_tokens, cancel=c), priority)
            result = future.result(timeout=600)
            if result.text.strip():
                break
            log.warning("empty generation for brain (attempt %s): prompt=%s output=%s secs=%s",
                        attempt, result.prompt_tokens, result.output_tokens, result.seconds)
        return {"answer": result.text, "seconds": result.seconds,
                "prompt_tokens": result.prompt_tokens, "output_tokens": result.output_tokens}

    def embed(self, texts: list[str], priority: int = Priority.EVENT_MEMORY) -> list[list[float]]:
        future = self.submit("embedding", lambda b, c: b.embed(texts, cancel=c), priority)
        return future.result(timeout=600).data

    def caption(self, image, question: str = "Describe this photo in one calm sentence.",
                priority: int = Priority.PHOTO_UNDERSTANDING) -> str:
        if hasattr(image, "convert"):
            image = image.convert("RGB")
        text = ""
        for attempt in (1, 2):
            future = self.submit("vision_small",
                                 lambda b, c: b.vision(image, question, max_new_tokens=120, cancel=c),
                                 priority)
            text = future.result(timeout=600).text.strip()
            if text:
                break
            log.warning("empty caption (attempt %s)", attempt)
        return text

    def summarize(self, transcript: str, priority: int = Priority.CONSOLIDATION) -> str:
        messages = [{"role": "user", "content":
                     "Summarise this conversation as one short event summary. Keep names and "
                     "times, omit small talk.\n\n" + transcript}]
        future = self.submit("transcript",
                             lambda b, c: b.chat(messages, max_new_tokens=160, cancel=c), priority)
        return future.result(timeout=900).text

    def detect_pii(self, text: str, priority: int = Priority.REMINDER_SAFETY) -> list[dict]:
        future = self.submit("pii", lambda b, c: b.token_classify(text), priority)
        return future.result(timeout=300).data or []

    # -- status ----------------------------------------------------------
    def status(self) -> dict:
        models = []
        with self._lock:
            for spec in ALL_MODELS:
                base = self.registry.status(spec)
                item = self._loaded.get(spec.key)
                meta = self.registry.metadata(spec.key)
                base.update({
                    "loaded": item is not None,
                    "ram_mb": round(item.ram_mb, 1) if item else 0.0,
                    "vram_mb": round(item.vram_mb, 1) if item else 0.0,
                    "load_seconds": item.load_seconds if item else None,
                    "current_task": item.current_task if item else None,
                    "last_inference_ms": item.last_ms if item else None,
                    "requests": item.requests if item else 0,
                    "last_error": item.last_error if item else None,
                    "licence": meta.get("licence"),
                    "downloaded_at": meta.get("downloaded_at"),
                    "path": meta.get("path"),
                })
                models.append(base)
            interactive_waiting = self._interactive_waiting
            running = self._running.priority if self._running else None
        return {
            "hardware": self.profile.as_dict(),
            "models": models,
            "interactive_waiting": interactive_waiting,
            "running_priority": running,
            "queue_depth": self._queue.qsize(),
            "rss_mb": round(_rss_mb(), 1),
        }

    def health_check(self, key: str) -> dict:
        """Actually load the model and run one tiny inference."""
        started = time.time()
        try:
            if key == "embedding":
                self.embed(["health check"], priority=Priority.REMINDER_SAFETY)
            elif key == "pii":
                self.detect_pii("health check")
            elif key in ("vision_small", "vision_large"):
                from PIL import Image

                self.submit(key, lambda b, c: b.vision(Image.new("RGB", (64, 64), "white"),
                                                       "Reply with one word.", 8, c),
                            Priority.LIVE_CAMERA).result(timeout=300)
            else:
                self.submit(key, lambda b, c: b.chat(
                    [{"role": "user", "content": "Reply with the single word: ok"}],
                    max_new_tokens=8, cancel=c),
                    Priority.LIVE_CAMERA).result(timeout=300)
            return {"key": key, "healthy": True, "seconds": round(time.time() - started, 1)}
        except Exception as exc:
            return {"key": key, "healthy": False, "error": str(exc)[:300],
                    "seconds": round(time.time() - started, 1)}


_manager: ModelManager | None = None
_manager_lock = threading.Lock()


def get_manager() -> ModelManager:
    global _manager
    with _manager_lock:
        if _manager is None:
            _manager = ModelManager()
        return _manager
