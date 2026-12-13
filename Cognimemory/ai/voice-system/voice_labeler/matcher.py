"""Match a speaker embedding against the saved voiceprints.

Decision bands (all thresholds come from config.yaml):

    score >= identified_threshold   -> "identified"
    uncertain_threshold <= score <  identified_threshold -> "uncertain"
    score <  uncertain_threshold    -> "unknown"  (persistent unknown_voice_N)

Overrides, in this order:
  * less than `min_speech_s` seconds of usable speech -> always "uncertain"
  * an unknown speaker that is very close to a stored unknown voice reuses
    that voice's ID, so the same stranger keeps the same ID across files
"""
from __future__ import annotations

import logging

import numpy as np

from .db import VoiceStore, normalize

log = logging.getLogger("voice_labeler.matcher")


def display_label(name: str, relation: str) -> str:
    name = (name or "").strip()
    relation = (relation or "").strip()
    if not name:
        return "unknown"
    if not relation or relation.lower() == "self":
        return name
    return f"{name} ({relation})"


class Matcher:
    def __init__(self, cfg, store: VoiceStore):
        self.cfg = cfg
        self.store = store

    # ------------------------------------------------------------------ helpers
    def _person_label(self, person: dict | None) -> str | None:
        if not person:
            return None
        if person["kind"] == "unknown":
            return person["name"] or None
        return display_label(person["name"], person["relation"])

    def _scores(self, embedding: np.ndarray) -> list[tuple[str, float, dict]]:
        scores: list[tuple[str, float, dict]] = []
        for person_id, centroid in self.store.centroids().items():
            person = self.store.get_person(person_id)
            if not person:
                continue
            if centroid.size != embedding.size:
                log.warning("skip %s: dimension mismatch %d vs %d", person_id, centroid.size, embedding.size)
                continue
            scores.append((person_id, float(np.dot(normalize(embedding), centroid)), person))
        scores.sort(key=lambda x: x[1], reverse=True)
        return scores

    # ------------------------------------------------------------------- match
    def match(self, embedding: np.ndarray | None, speech_s: float) -> dict:
        identified_thr = float(self.cfg.get("matching.identified_threshold"))
        uncertain_thr = float(self.cfg.get("matching.uncertain_threshold"))
        min_speech = float(self.cfg.get("matching.min_speech_s"))
        reuse_thr = float(self.cfg.get("matching.unknown_reuse_threshold"))

        result = {
            "person_id": None,
            "name": "",
            "relation": "",
            "display_label": "unknown",
            "status": "unknown",
            "match_score": 0.0,
            "best_guess": None,
        }
        if embedding is None:
            return result

        scores = self._scores(embedding)
        known = [(pid, s, p) for pid, s, p in scores if p["kind"] == "known"]
        unknowns = [(pid, s, p) for pid, s, p in scores if p["kind"] == "unknown"]
        best_pid, best_score, best_person = known[0] if known else (None, 0.0, None)

        result["match_score"] = round(float(best_score), 4)

        if speech_s < min_speech:
            result["status"] = "uncertain"
            result["best_guess"] = self._person_label(best_person) if best_person else None
            return result

        if best_person is not None and best_score >= identified_thr:
            result.update(
                person_id=best_pid,
                name=best_person["name"],
                relation=best_person["relation"],
                display_label=display_label(best_person["name"], best_person["relation"]),
                status="identified",
                best_guess=None,
            )
            return result

        if best_person is not None and best_score >= uncertain_thr:
            result["status"] = "uncertain"
            result["best_guess"] = self._person_label(best_person)
            return result

        # ---- unknown voice: reuse a stored one when it is very close --------
        if unknowns and unknowns[0][1] >= reuse_thr:
            pid, score, person = unknowns[0]
            log.info("unknown voice matches stored %s (%.3f)", person["name"], score)
            self.store.add_voiceprint(pid, embedding, source="process")
            result.update(
                person_id=pid,
                name=person["name"],
                relation="",
                display_label=person["name"],
                status="unknown",
            )
            result["match_score"] = round(float(score), 4)
            return result

        index = self.store.next_unknown_index()
        name = f"unknown_voice_{index}"
        pid = self.store.add_person(name=name, relation="", kind="unknown", person_id=f"p_{name}")
        self.store.add_voiceprint(pid, embedding, source="process")
        log.info("new unknown voice %s (person_id=%s)", name, pid)
        result.update(person_id=pid, name=name, relation="", display_label=name, status="unknown")
        return result

    # ------------------------------------------------------------ adaptive update
    def maybe_adapt(self, person_id: str, score: float, embedding: np.ndarray | None) -> bool:
        """Average a very confident embedding into the person's voiceprint."""
        if not self.cfg.get("adaptive_voiceprint.enabled", False):
            return False
        if embedding is None or person_id is None:
            return False
        min_score = float(self.cfg.get("adaptive_voiceprint.min_score"))
        max_prints = int(self.cfg.get("adaptive_voiceprint.max_prints_per_person"))
        person = self.store.get_person(person_id)
        if not person or person["kind"] != "known":
            return False
        if score < min_score:
            return False
        if self.store.count_voiceprints(person_id) >= max_prints:
            return False
        self.store.add_voiceprint(person_id, embedding, source="adaptive", quality=score)
        log.info("adapted voiceprint for %s (score %.3f)", person["name"], score)
        return True
