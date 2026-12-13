"""Optional Liquid brain on top of the evidence-grounded memory_core answer.

The brain never decides what is true: memory_core retrieves evidence and
abstains when there is none; the Liquid model only rewrites the already
grounded claims into a short spoken sentence.  If the brain is missing or
fails, the original answer is returned unchanged and the error is reported.

Enable with COGNIMEMORY_USE_LIQUID_BRAIN=1 (default off so existing installs
keep their current behaviour until the model is downloaded).
"""
from __future__ import annotations

import logging
import os

from .manager import Priority, get_manager
from .registry import RegistryError

log = logging.getLogger(__name__)


def enabled() -> bool:
    return os.environ.get("COGNIMEMORY_USE_LIQUID_BRAIN", "0") in ("1", "true", "yes")


def answer(service, question: str, *, priority: int = Priority.LIVE_QUESTION) -> dict:
    base = service.assistant.ask(question)
    if not enabled() or base.get("abstained"):
        return base
    context_parts = [c.get("text", "") for c in base.get("claims", []) if c.get("text")]
    context_parts += [c.get("title") or c.get("snippet") or "" for c in base.get("citations", [])]
    context = "\n".join(p for p in context_parts if p)[:6000]
    if not context:
        return base
    manager = get_manager()
    if not manager.registry.is_installed("brain"):
        return base
    try:
        out = manager.ask(question, context, priority=priority)
    except (RegistryError, Exception) as exc:  # keep the grounded answer
        log.warning("Liquid brain failed, returning memory_core answer: %s", exc)
        base["liquid_error"] = str(exc)[:300]
        return base
    base["spoken_answer"] = out["answer"]
    base["answer_source"] = "liquid:LFM2.5-1.2B-Instruct"
    base["liquid_seconds"] = out["seconds"]
    return base
