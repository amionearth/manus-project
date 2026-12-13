"""Live assistant: deterministic intent routing + evidence retrieval.

Design: rules first (fast, predictable), memory_core retrieval second.
No cloud calls and no language model is required for v1.
"""
from __future__ import annotations

import re
import time
from datetime import timedelta
from typing import Any
from zoneinfo import ZoneInfo

from . import contracts, jobs
from .adapters.memory import MemoryAdapter
from .config import Config
from .db import Store
from .ids import iso, new_id, utc_now
from .registry import PersonRegistry
from .reminders import ReminderService, extract_commitment, parse_due

STOPWORDS = {"the", "a", "an", "my", "me", "i", "did", "do", "does", "was", "were", "is", "are",
             "what", "who", "where", "when", "how", "and", "or", "to", "of", "in", "on", "at",
             "you", "we", "us", "it", "this", "that", "about", "say", "said", "tell", "visit",
             "visited", "come", "came", "here", "yesterday", "today", "last", "time", "please"}


def normalize(q: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s?]", " ", q.lower())).strip()


def keywords(q: str) -> list[str]:
    return [w for w in normalize(q).split() if w not in STOPWORDS and len(w) > 1]


class LiveAssistant:
    def __init__(self, cfg: Config, store: Store, memory: MemoryAdapter,
                 reminders: ReminderService, registry: PersonRegistry):
        self.cfg = cfg
        self.store = store
        self.memory = memory
        self.reminders = reminders
        self.registry = registry
        self.tz = ZoneInfo(cfg.timezone_name)

    # -- public ----------------------------------------------------------
    def ask(self, question: str, *, user_id: str | None = None, now: str | None = None) -> dict[str, Any]:
        question = question.strip()
        if not question:
            raise ValueError("empty question")
        started = time.perf_counter()
        repeats = self._repeat_count(question)
        with jobs.LIVE:  # P0: background workers stop starting new inference
            intent, answer = self._route(question, user_id, now)
            if repeats >= 2:
                answer["spoken_answer"] = ("We talked about this a moment ago. "
                                           + answer["spoken_answer"])
                answer["claims"].append({"text": "The same question was asked "
                                         f"{repeats + 1} times in the last 30 minutes.",
                                         "kind": "system_event", "confidence": 1.0})
        answer["latency_ms"] = int((time.perf_counter() - started) * 1000)
        answer["intent"] = intent
        answer["repeat_count"] = repeats + 1
        contracts.validate({k: answer[k] for k in (
            "schema_version", "answer_id", "question", "abstained", "spoken_answer",
            "caregiver_answer", "claims", "citations", "created_at")}, "memory.answer.completed")
        self.store.execute(
            "INSERT INTO questions(question_id, user_id, text, normalized, asked_at) VALUES (?,?,?,?,?)",
            (new_id("audit"), user_id, question, normalize(question), iso(utc_now())))
        self.store.audit("assistant.asked", user_id=user_id, detail={"intent": intent, "abstained": answer["abstained"]})
        return answer

    def _repeat_count(self, question: str) -> int:
        since = iso(utc_now() - timedelta(minutes=30))
        row = self.store.one(
            "SELECT COUNT(*) AS n FROM questions WHERE normalized=? AND asked_at>=?",
            (normalize(question), since))
        return int(row["n"]) if row else 0

    def _new_answer(self, question: str, spoken: str, caregiver: str, claims: list[dict[str, Any]],
                    citations: list[dict[str, Any]], *, abstained: bool = False) -> dict[str, Any]:
        return {
            "schema_version": "1.0",
            "answer_id": new_id("audit"),
            "question": question,
            "abstained": abstained,
            "spoken_answer": spoken,
            "caregiver_answer": caregiver,
            "claims": claims,
            "citations": citations,
            "created_at": iso(utc_now()),
            "evidence_class": "said" if claims else "inferred",
        }

    # -- routing ---------------------------------------------------------
    def _route(self, question: str, user_id: str | None, now: str | None) -> tuple[str, dict[str, Any]]:
        low = question.lower()
        if extract_commitment(question):
            return "reminder", self._handle_reminder(question, user_id)
        if re.search(r"\b(who (visited|came|was here|did i meet)|who was with me)\b", low):
            return "who_visited", self._who_visited(question)
        if re.search(r"\bwhere (is|are|did i (put|leave)|did i last see)\b", low):
            return "where_is", self._where_is(question, now)
        if re.search(r"\b(who is this|what is this|what is that)\b", low):
            return "camera", self._new_answer(
                question, "I can't tell from words alone. Please take a photo with the camera button and I'll look.",
                "Camera intent requires a live image; no image was supplied with this question.",
                [], [], abstained=True)
        if re.search(r"\b(summary|what did i do|what happened|today|yesterday)\b", low):
            return "summary", self._summary(question, low)
        return "memory", self._memory_question(question, now)

    def _handle_reminder(self, question: str, user_id: str | None) -> dict[str, Any]:
        task = self.reminders.from_utterance(question, created_by="user", created_by_user=user_id)
        if not task:
            return self._new_answer(question, "I didn't catch a clear task there.",
                                    "No commitment phrase matched.", [], [], abstained=True)
        if task["status"] == "pending":
            local = (task["due_at_local"] or "")[:16].replace("T", " ")
            spoken = f"Okay. I will remind you to {task['title'].lower()} at {local}."
        else:
            spoken = (f"I wrote down: {task['title']}. I don't have a clear time yet, "
                      "so a family member can set one.")
        return self._new_answer(question, spoken,
                                f"Task {task['task_id']} created with status {task['status']}.",
                                [{"text": task["title"], "kind": "said", "confidence": task["confidence"]}],
                                [{"type": "task", "id": task["task_id"]}])

    def _who_visited(self, question: str) -> dict[str, Any]:
        since = iso(utc_now() - timedelta(days=3))
        rows = self.store.query(
            "SELECT e.event_id, e.occurred_at, p.person_id, p.name, p.relation, p.status, ep.confidence"
            " FROM events e JOIN event_people ep ON ep.event_id=e.event_id"
            " JOIN people p ON p.person_id=ep.person_id"
            " WHERE e.occurred_at>=? ORDER BY e.occurred_at DESC LIMIT 20", (since,))
        if not rows:
            mem = self._memory_query(question)
            if mem and not mem["abstained"]:
                return mem
            return self._new_answer(question, "I don't have a record of a visitor in the last few days.",
                                    "No event_people rows in the last 3 days.", [], [], abstained=True)
        seen: dict[str, dict[str, Any]] = {}
        claims, citations = [], []
        for r in rows:
            if r["status"] in ("identified", "confirmed") and r["name"]:
                seen.setdefault(r["person_id"], {"name": r["name"], "relation": r["relation"],
                                                 "time": r["occurred_at"], "event": r["event_id"]})
        if not seen:
            return self._new_answer(
                question, "Someone visited, but I'm not sure who it was. A family member can help name them.",
                "Events exist but no person was identified with sufficient confidence.",
                [{"text": "Unidentified visitor(s) recorded.", "kind": "observed", "confidence": 0.5}],
                [{"type": "event", "id": rows[0]["event_id"]}], abstained=True)
        parts = []
        for pid, info in list(seen.items())[:3]:
            label = f"{info['name']} ({info['relation']})" if info["relation"] else info["name"]
            parts.append(label)
            claims.append({"text": f"{label} was present at {info['time'][:16].replace('T', ' ')}.",
                           "kind": "said", "confidence": 0.8})
            citations.append({"type": "event", "id": info["event"]})
            citations.append({"type": "person", "id": pid})
        spoken = "You had a visitor: " + ", ".join(parts) + "."
        return self._new_answer(question, spoken,
                                "Derived from diarized, identified speakers in recent events.", claims, citations)

    def _where_is(self, question: str, now: str | None) -> dict[str, Any]:
        mem = self._memory_query(question, now)
        if mem and not mem["abstained"]:
            return mem
        words = keywords(question)
        rows = []
        if words:
            like = "%" + words[0] + "%"
            rows = self.store.query(
                "SELECT u.*, e.occurred_at FROM utterances u JOIN events e ON e.event_id=u.event_id"
                " WHERE u.text LIKE ? ORDER BY e.occurred_at DESC LIMIT 5", (like,))
        if rows:
            r = rows[0]
            when = r["occurred_at"][:16].replace("T", " ")
            claims = [{"text": f"Someone mentioned '{words[0]}' at {when}: \"{r['text'][:120]}\"",
                       "kind": "said", "confidence": r["confidence"] or 0.5}]
            return self._new_answer(question, f"I heard '{words[0]}' mentioned at {when}. I can't see where it is now.",
                                    "No state/location assertion was found; only a mention.", claims,
                                    [{"type": "utterance", "id": r["utterance_id"]},
                                     {"type": "event", "id": r["event_id"]}], abstained=True)
        return self._new_answer(question, "I don't know where that is. I don't have a reliable sighting.",
                                "No matching memory evidence.", [], [], abstained=True)

    def _summary(self, question: str, low: str) -> dict[str, Any]:
        days = 1 if "today" in low else 2
        since = iso(utc_now() - timedelta(days=days))
        events = self.store.query("SELECT * FROM events WHERE occurred_at>=? ORDER BY occurred_at DESC LIMIT 10",
                                  (since,))
        tasks = self.reminders.list_tasks(limit=10)
        claims, citations = [], []
        for e in events:
            people = self.store.query(
                "SELECT p.name FROM event_people ep JOIN people p ON p.person_id=ep.person_id"
                " WHERE ep.event_id=? AND ep.status='identified'", (e["event_id"],))
            names = ", ".join(p["name"] for p in people if p["name"]) or "someone"
            claims.append({"text": f"{e['occurred_at'][:16].replace('T', ' ')}: an event with {names}.",
                           "kind": "observed", "confidence": 0.9})
            citations.append({"type": "event", "id": e["event_id"]})
        pending = [t for t in tasks if t["status"] in ("pending", "needs_scheduling")]
        if pending:
            claims.append({"text": f"{len(pending)} reminder(s) are open, e.g. '{pending[0]['title']}'.",
                           "kind": "system_event", "confidence": 1.0})
            citations.append({"type": "task", "id": pending[0]["task_id"]})
        if not claims:
            return self._new_answer(question, "I don't have anything recorded for that time.",
                                    "No events in the period.", [], [], abstained=True)
        spoken = claims[0]["text"] + (" There are also open reminders." if pending else "")
        return self._new_answer(question, spoken, " | ".join(c["text"] for c in claims), claims, citations)

    def _memory_question(self, question: str, now: str | None) -> dict[str, Any]:
        mem = self._memory_query(question, now)
        if mem and not mem["abstained"]:
            return mem
        words = keywords(question)
        rows = []
        if words:
            clauses = " OR ".join(["u.text LIKE ?"] * min(len(words), 3))
            params = ["%" + w + "%" for w in words[:3]]
            rows = self.store.query(
                f"SELECT u.*, e.occurred_at FROM utterances u JOIN events e ON e.event_id=u.event_id"
                f" WHERE {clauses} ORDER BY e.occurred_at DESC LIMIT 5", params)
        if rows:
            claims = [{"text": f"{r['display_label'] or 'Someone'} said: \"{r['text'][:160]}\"",
                       "kind": "said", "confidence": r["confidence"] or 0.5} for r in rows[:3]]
            citations = [{"type": "utterance", "id": r["utterance_id"]} for r in rows[:3]]
            spoken = claims[0]["text"]
            return self._new_answer(question, spoken, "Matched transcript text; no semantic assertion.", claims, citations)
        return self._new_answer(question, "I don't know. I couldn't find anything about that in your memories.",
                                "memory_core abstained and no transcript match was found.", [], [], abstained=True)

    def _memory_query(self, question: str, now: str | None = None) -> dict[str, Any] | None:
        if not self.memory.available():
            return None
        try:
            result = self.memory.query(question, now=now)
        except Exception as exc:
            self.store.audit("memory.query_failed", detail={"error": str(exc)})
            return None
        detail = result.get("detail", {})
        claims = []
        citations = []
        for c in detail.get("claims", [])[:5]:
            claims.append({"text": c.get("text", ""), "kind": c.get("kind", "inferred"),
                           "confidence": float(c.get("confidence") or 0.0)})
            cite = c.get("citation") or {}
            if cite.get("source_id"):
                citations.append({"type": "source", "id": cite["source_id"]})
        for eid in detail.get("retrieved_event_ids", [])[:3]:
            citations.append({"type": "memory_event", "id": eid})
        abstained = bool(detail.get("abstained", True))
        return self._new_answer(question, result.get("spoken", ""), detail.get("answer", ""),
                                claims, citations, abstained=abstained)
