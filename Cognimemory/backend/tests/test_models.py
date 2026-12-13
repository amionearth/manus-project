"""Model stack tests: catalogue, approval gate, priority scheduling."""
from __future__ import annotations

import threading
import time

import pytest

from comem.models.manager import INTERACTIVE, ModelManager, Priority
from comem.models.registry import ModelRegistry
from comem.models.specs import ALL_MODELS, EXCLUDED_MODELS, REQUIRED_MODELS, by_key


def test_catalogue_has_required_liquid_models():
    ids = {s.hf_id for s in REQUIRED_MODELS}
    assert "LiquidAI/LFM2.5-1.2B-Instruct" in ids
    assert "LiquidAI/LFM2.5-VL-450M" in ids
    assert "LiquidAI/LFM2.5-VL-1.6B" in ids
    assert "LiquidAI/LFM2.5-Embedding-350M" in ids
    assert "LiquidAI/LFM2-2.6B-Transcript" in ids
    assert "LiquidAI/LFM2.5-Encoder-350M-PII-Detector" in ids
    assert all(s.hf_id.startswith("LiquidAI/") for s in ALL_MODELS)
    assert any("24B" in e for e in EXCLUDED_MODELS)


def test_registry_status_is_filesystem_truth(tmp_path):
    reg = ModelRegistry(tmp_path)
    status = reg.status(by_key("brain"))
    assert status["installed"] is False
    assert status["size_mb"] == 0
    assert status["runtime"] == "transformers"


def test_download_requires_explicit_approval(tmp_path, monkeypatch):
    mgr = ModelManager(ModelRegistry(tmp_path))
    called = {"n": 0}
    monkeypatch.setattr(mgr.registry, "download", lambda *a, **k: called.update(n=1))
    with pytest.raises(PermissionError):
        mgr.download("brain")
    assert called["n"] == 0
    mgr.approve_download("brain")
    mgr.download("brain")
    assert called["n"] == 1
    mgr.unload_all()


class _FakeBackend:
    def __init__(self):
        self.cancelled = False

    def chat(self, messages, max_new_tokens=10, cancel=None, temperature=0.0):
        class R:
            text = "ok"
            seconds = 0.0
            prompt_tokens = 1
            output_tokens = 1
        while cancel and not cancel.is_set():
            time.sleep(0.05)
        return R()


def test_interactive_request_preempts_background(tmp_path, monkeypatch):
    from comem.models import manager as mmod

    mgr = ModelManager(ModelRegistry(tmp_path))
    fake = _FakeBackend()
    monkeypatch.setattr(mgr, "load", lambda key, reason="x": None)
    monkeypatch.setattr(mgr, "_check_pressure", lambda: None)
    monkeypatch.setitem(mgr._loaded, "brain", mmod._Loaded(
        spec=by_key("brain"), backend=fake, loaded_at=time.time()))

    background = mgr.submit("brain", lambda b, c: b.chat([], cancel=c),
                            Priority.CONSOLIDATION)
    time.sleep(0.4)
    assert mgr._running is not None
    mgr.submit("brain", lambda b, c: b.chat([], cancel=c), Priority.LIVE_QUESTION)
    time.sleep(0.5)
    # Background generation was cancelled by the interactive request.
    from comem import jobs
    assert jobs.BACKGROUND_PAUSED is True
    try:
        background.result(timeout=5)
    except Exception:
        pass
    mgr.unload_all()


def test_priority_values_follow_product_order():
    order = [Priority.LIVE_QUESTION, Priority.LIVE_CAMERA, Priority.REMINDER_SAFETY,
             Priority.LIVE_FAMILY, Priority.CAPTURE, Priority.TRANSCRIBE,
             Priority.PHOTO_UNDERSTANDING, Priority.EVENT_MEMORY,
             Priority.CONSOLIDATION, Priority.DAILY]
    assert order == sorted(order)
    assert Priority.LIVE_QUESTION in INTERACTIVE
