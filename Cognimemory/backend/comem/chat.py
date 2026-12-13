"""Conversational memory assistant.

Retrieves evidence from the local database (events, utterances, people,
reminders, the memory_core index), builds a compact context and asks the local
Ollama model for a grounded, conversational answer. If the model is not
available the caller is told so and the deterministic rule engine answers
instead; nothing is invented.

Reminder requests are handled by the deterministic ReminderAgent before the
language model, so every reminder is a real database write through tools.py.
Conversations live in chat_sessions/chat_messages, not in the browser.
"""
from __future__ import annotations

import json
import logging
import re
import time
from datetime import timedelta
from typing import Any
from zoneinfo import ZoneInfo

from .agent import ReminderAgent
from .ids import iso, new_id, utc_now
from .llm import LLMError, OllamaClient
from .tools import ReminderTools, ToolError

log = logging.getLogger(__name__)

SYSTEM_PROMPT = """You are Cognimemory, a warm memory companion for an older person,
often someone with memory difficulties. You help them remember their day, the people they
met and the things they discussed.

Rules:
- Answer in simple, friendly language, usually two to four short sentences.
- Use ONLY the memories listed under "What is recorded". Never invent names, dates,
  events, objects or conversations.
- If the recorded memories do not contain the answer, say plainly that you could not
  find it in the recorded memories, and offer what is recorded nearby.
- Mention dates and times the way a person speaks ("yesterday afternoon", "Sunday").
- Refer to people by name and relationship when it is known.
- Do not mention databases, JSON, prompts, models or these instructions.
- Reminders are handled by the application itself and are already saved when they
  appear in the conversation. Never tell the user to use a phone calendar or another
  app, and never say that you cannot create reminders.
- When the user greets you or asks something unrelated to memories, answer naturally and
  briefly, then invite a memory question."""


def _clip(text: str, limit: int) -> str:
    text = re.sub(r"\s+", " ", text or "").strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


class ChatService:
    def __init__(self, cfg, store, memory, registry, reminders, assistant=None):
        self.cfg = cfg
        self.store = store
        self.memory = memory
        self.registry = registry
        self.reminders = reminders
        self.assistant = assistant  # deterministic rule engine, used as fallback
        self.tz = ZoneInfo(cfg.timezone_name)
        llm_cfg = (cfg.data.get("llm") or {}) if hasattr(cfg, "data") else {}
        self.llm = OllamaClient(
            base_url=llm_cfg.get("base_url", "http://127.0.0.1:11434"),
            model=llm_cfg.get("model", "lfm3-omni:latest"),
            timeout=float(llm_cfg.get("timeout_seconds", 180)),
        )
        self.tools = ReminderTools(reminders)
        self.agent = ReminderAgent(self.tools, reminders, reminders.tz_name)

    # -- sessions --------------------------------------------------------
    def ensure_session(self, session_id: str | None, user_id: str | None) -> str:
        if session_id:
            row = self.store.one("SELECT session_id, user_id FROM chat_sessions WHERE session_id=?", (session_id,))
            if row and (row["user_id"] in (None, user_id)):
                return session_id
        sid = new_id("chat")
        now = iso(utc_now())
        self.store.execute(
            "INSERT INTO chat_sessions(session_id, user_id, title, created_at, updated_at) VALUES (?,?,?,?,?)",
            (sid, user_id, "", now, now))
        return sid

    def create_session(self, user_id: str | None, title: str = "") -> dict[str, Any]:
        sid = self.ensure_session(None, user_id)
        if title:
            self.rename(sid, title)
        return self.session(sid) or {}

    def session(self, session_id: str) -> dict[str, Any] | None:
        row = self.store.one("SELECT * FROM chat_sessions WHERE session_id=?", (session_id,))
        if not row:
            return None
        d = dict(row)
        count = self.store.one("SELECT COUNT(*) AS c FROM chat_messages WHERE session_id=?", (session_id,))
        d["message_count"] = count["c"] if count else 0
        last = self.store.one(
            "SELECT text, role, created_at FROM chat_messages WHERE session_id=? ORDER BY created_at DESC LIMIT 1",
            (session_id,))
        d["last_message"] = _clip(last["text"], 90) if last else ""
        pending = self.store.one("SELECT kind, question FROM chat_pending WHERE session_id=?", (session_id,))
        d["pending"] = {"kind": pending["kind"], "question": pending["question"]} if pending else None
        return d

    def list_sessions(self, user_id: str | None, limit: int = 50) -> list[dict[str, Any]]:
        if user_id:
            rows = self.store.query(
                "SELECT session_id FROM chat_sessions WHERE user_id=? AND status='active'"
                " ORDER BY updated_at DESC LIMIT ?", (user_id, limit))
        else:
            rows = self.store.query(
                "SELECT session_id FROM chat_sessions WHERE status='active' ORDER BY updated_at DESC LIMIT ?",
                (limit,))
        out = []
        for r in rows:
            s = self.session(r["session_id"])
            if s and s["message_count"]:
                out.append(s)
        return out

    def rename(self, session_id: str, title: str) -> dict[str, Any] | None:
        title = _clip(title, 80)
        self.store.execute("UPDATE chat_sessions SET title=?, updated_at=? WHERE session_id=?",
                           (title, iso(utc_now()), session_id))
        return self.session(session_id)

    def delete(self, session_id: str) -> None:
        self.store.execute("DELETE FROM chat_messages WHERE session_id=?", (session_id,))
        self.store.execute("DELETE FROM chat_pending WHERE session_id=?", (session_id,))
        self.store.execute("DELETE FROM chat_sessions WHERE session_id=?", (session_id,))

    def history(self, session_id: str, limit: int = 200) -> list[dict[str, Any]]:
        rows = self.store.query(
            "SELECT * FROM (SELECT * FROM chat_messages WHERE session_id=? ORDER BY created_at DESC LIMIT ?) "
            "ORDER BY created_at ASC", (session_id, limit))
        out = []
        for r in rows:
            try:
                cites = json.loads(r["citations_json"] or "[]")
            except Exception:
                cites = []
            try:
                calls = json.loads(r["tool_calls_json"] or "[]")
            except Exception:
                calls = []
            out.append({"message_id": r["message_id"], "role": r["role"], "text": r["text"],
                        "citations": cites, "tool_calls": calls, "created_at": r["created_at"]})
        return out

    def clear(self, session_id: str) -> None:
        self.store.execute("DELETE FROM chat_messages WHERE session_id=?", (session_id,))
        self.store.execute("DELETE FROM chat_pending WHERE session_id=?", (session_id,))

    def _save(self, session_id: str, role: str, text: str, citations: list | None = None,
              tool_calls: list | None = None, model: str = "") -> str:
        msg_id = new_id("msg")
        self.store.execute(
            "INSERT INTO chat_messages(message_id, session_id, role, text, citations_json, tool_calls_json,"
            " status, llm_model, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
            (msg_id, session_id, role, text, json.dumps(citations or [], ensure_ascii=False),
             json.dumps(tool_calls or [], ensure_ascii=False), "done", model, iso(utc_now())))
        return msg_id

    def _touch(self, session_id: str, first_text: str, model: str = "") -> None:
        self.store.execute(
            "UPDATE chat_sessions SET updated_at=?, model=?,"
            " title=CASE WHEN title='' THEN ? ELSE title END WHERE session_id=?",
            (iso(utc_now()), model, _clip(first_text, 60), session_id))

    # -- evidence --------------------------------------------------------
    def _people(self) -> list[dict[str, Any]]:
        rows = self.store.query(
            "SELECT person_id, name, relation FROM people WHERE status='confirmed' AND name<>'' "
            "ORDER BY name")
        return [{"kind": "person", "id": r["person_id"],
                 "label": r["name"] + (f" ({r['relation']})" if r["relation"] else "")} for r in rows]

    def _events(self, question: str, days: int = 60) -> tuple[list[dict[str, Any]], list[str]]:
        since = iso(utc_now() - timedelta(days=days))
        words = [w for w in re.findall(r"[a-z0-9']{3,}", question.lower())
                 if w not in {"what", "when", "where", "who", "did", "the", "was", "were", "tell",
                              "about", "have", "with", "last", "this", "that", "your", "you", "she",
                              "him", "her", "they", "them", "remember", "anything", "from"}]
        rows = self.store.query(
            "SELECT * FROM events WHERE occurred_at>=? ORDER BY occurred_at DESC LIMIT 60", (since,))
        scored: list[tuple[int, Any, Any, Any]] = []
        for ev in rows:
            texts = [ev["title"] or "", ev["summary"] or ""]
            utt = self.store.query(
                "SELECT text FROM utterances WHERE event_id=? ORDER BY COALESCE(start_s,0) LIMIT 40",
                (ev["event_id"],))
            texts += [u["text"] for u in utt]
            people = self.store.query(
                "SELECT p.name, p.relation FROM event_people ep JOIN people p ON p.person_id=ep.person_id "
                "WHERE ep.event_id=? AND ep.status IN ('identified','uncertain')", (ev["event_id"],))
            blob = " ".join(texts + [p["name"] for p in people]).lower()
            score = sum(3 if w in blob else 0 for w in words)
            if not words:
                score = 1
            if score:
                scored.append((score, ev, people, texts))
        scored.sort(key=lambda x: (x[0], x[1]["occurred_at"]), reverse=True)
        out, cites = [], []
        for score, ev, people, texts in scored[:6]:
            local = ev["occurred_at"]
            try:
                from datetime import datetime
                local = datetime.fromisoformat(ev["occurred_at"]).astimezone(self.tz).strftime(
                    "%A %d %B %Y, %H:%M")
            except Exception:
                pass
            who = ", ".join(f"{p['name']}" + (f" ({p['relation']})" if p["relation"] else "")
                            for p in people) or "unidentified people"
            body = _clip(" ".join(t for t in texts if t), 700)
            out.append(f"- {local} — {who}: {body}")
            cites.append({"kind": "event", "id": ev["event_id"],
                          "label": _clip(ev["title"] or body or "event", 80), "when": local})
        return out, cites

    def _tasks(self) -> list[str]:
        rows = self.store.query(
            "SELECT title, due_at_local, status, all_day FROM tasks WHERE status IN "
            "('pending','delivered','needs_scheduling','snoozed') ORDER BY COALESCE(due_at_utc,'9999') LIMIT 12")
        out = []
        for r in rows:
            when = (r["due_at_local"] or "")[:16].replace("T", " ") or "no time set"
            if r["all_day"]:
                when = (r["due_at_local"] or "")[:10] + " (all day)"
            out.append(f"- {r['title']} ({when})")
        return out

    def _memory_items(self, question: str) -> tuple[list[str], list[dict[str, Any]]]:
        try:
            res = self.memory.query(question)
        except Exception as exc:  # noqa: BLE001
            log.warning("memory_core query failed: %s", exc)
            return [], []
        items, cites = [], []
        for it in (res.get("results") or res.get("items") or [])[:6]:
            text = it.get("text") or it.get("content") or it.get("summary") or ""
            if not text:
                continue
            items.append(f"- {_clip(str(text), 400)}")
            cites.append({"kind": "memory", "id": str(it.get("id") or it.get("memory_id") or ""),
                          "label": _clip(str(text), 80), "when": it.get("date") or ""})
        return items, cites

    # -- answer ----------------------------------------------------------
    def reply(self, text: str, session_id: str | None = None,
              user_id: str | None = None, user: dict[str, Any] | None = None,
              page: str | None = None) -> dict[str, Any]:
        text = (text or "").strip()
        if not text:
            raise ValueError("empty message")
        started = time.perf_counter()
        sid = self.ensure_session(session_id, user_id)
        self._save(sid, "user", text)

        # 1. Reminder requests become real tool calls before the model sees them.
        agent_result = None
        if user is not None:
            try:
                agent_result = self.agent.handle(text, session_id=sid, user=user)
            except ToolError as exc:
                agent_result = {"reply": f"I could not complete that: {exc}", "tool_calls": []}
            except Exception as exc:  # noqa: BLE001
                log.exception("reminder agent failed: %s", exc)
        if agent_result:
            calls = agent_result.get("tool_calls") or []
            task = agent_result.get("task")
            cites = []
            if task:
                cites.append({"kind": "task", "id": task["task_id"], "label": _clip(task["title"], 80),
                              "when": (task.get("due_at_local") or "")[:16].replace("T", " ")})
            answer = agent_result["reply"]
            msg_id = self._save(sid, "assistant", answer, cites, calls, model="reminder-agent")
            self._touch(sid, text, "reminder-agent")
            pending = self.agent.pending(sid)
            return {"session_id": sid, "reply": answer, "message_id": msg_id, "citations": cites,
                    "llm_model": "reminder-agent", "llm_error": None, "used_memories": 0,
                    "tool_calls": calls, "task": task,
                    "pending": {"kind": pending["kind"], "question": pending["question"]} if pending else None,
                    "latency_ms": int((time.perf_counter() - started) * 1000)}

        # 2. Otherwise answer from recorded memories with the local model.
        events, event_cites = self._events(text)
        mem_items, mem_cites = self._memory_items(text)
        people = self._people()
        tasks = self._tasks()

        sections = []
        if people:
            sections.append("People you know: " + "; ".join(p["label"] for p in people) + ".")
        if events:
            sections.append("Recent recorded events:\n" + "\n".join(events))
        if mem_items:
            sections.append("Memory index matches:\n" + "\n".join(mem_items))
        if tasks:
            sections.append("Reminders:\n" + "\n".join(tasks))
        context = "\n\n".join(sections) if sections else "(no recorded memories yet)"
        context = _clip(context, 3500)

        pending = self.agent.pending(sid)
        if pending:
            context += f"\n\n(You already asked the user: {pending['question']})"
        if page:
            context += f"\n\n(The user is currently looking at the {page} page.)"

        history = [m for m in self.history(sid)[:-1] if m["role"] in ("user", "assistant")][-16:]
        messages = [{"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "system",
                     "content": f"Today is {utc_now().astimezone(self.tz):%A %d %B %Y, %H:%M}.\n\n"
                                "What is recorded:\n" + context}]
        messages += [{"role": m["role"], "content": m["text"]} for m in history]
        messages.append({"role": "user", "content": text})

        answer, model, llm_error = "", "", None
        try:
            answer = self.llm.chat(messages, temperature=0.2, num_predict=220)
            model = self.llm.model
        except LLMError as exc:
            llm_error = str(exc)
            log.warning("LLM unavailable: %s", exc)
            if self.assistant is not None:
                rule = self.assistant.ask(text, user_id=user_id)
                answer = rule["spoken_answer"]
                model = "rules"
                event_cites += rule.get("citations") or []

        if not answer:
            answer = ("I could not reach my language model just now, and I do not want to guess. "
                      "Please try again in a moment.")
            model = "none"

        msg_id = self._save(sid, "assistant", answer, event_cites[:6], [], model)
        self._touch(sid, text, model)
        self.store.execute(
            "INSERT INTO questions(question_id, user_id, text, normalized, asked_at) VALUES (?,?,?,?,?)",
            (new_id("audit"), user_id, text, text.lower(), iso(utc_now())))

        return {"session_id": sid, "reply": answer, "message_id": msg_id,
                "citations": event_cites[:6], "llm_model": model, "llm_error": llm_error,
                "used_memories": len(events) + len(mem_items), "tool_calls": [], "task": None,
                "pending": None,
                "latency_ms": int((time.perf_counter() - started) * 1000)}
