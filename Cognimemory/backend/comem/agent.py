"""Deterministic reminder agent.

Turns natural-language reminder requests into real tool calls (see tools.py).
It runs before the language model: the model is good at conversation, but date
arithmetic and database writes must be exact. When information is missing the
agent asks one short follow-up question and stores the unfinished request in
chat_pending, so it survives navigation, restarts and voice input.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from .ids import iso, parse_iso, utc_now
from .reminders import WEEKDAYS, parse_due, parse_time_only
from .tools import ReminderTools, ToolError

CREATE_RE = re.compile(
    r"\b(?:remind me(?:\s+(?:to|about))?|set (?:a|an|the)?\s*reminder(?:\s+(?:to|about))?|"
    r"make (?:a|an|the)?\s*reminder(?:\s+(?:to|about))?|create (?:a|an|the)?\s*reminder(?:\s+(?:to|about))?|"
    r"can you remind me(?:\s+(?:to|about))?|add (?:a|an|the)?\s*reminder(?:\s+(?:to|about))?)\s+(?P<action>.+)",
    re.I)
LIST_RE = re.compile(
    r"\b(what|which|show|list|any|do i have|are there)\b.*\b(reminders?|tasks?|to-?do|schedule|appointments?)\b"
    r"|\bwhat do i have\b|\bmy reminders?\b|\bwhat'?s (on|next) (today|tomorrow)\b", re.I)
DONE_RE = re.compile(
    r"\b(i (?:have )?(?:took|taken|did|finished|completed)|mark\b.*\b(?:done|complete)|"
    r"(?:done|completed|finished) (?:with )?(?:my|the|that))\b", re.I)
CANCEL_RE = re.compile(r"\b(cancel|delete|remove|forget)\b.*\b(reminder|task|appointment)\b|"
                       r"\bcancel (?:my|the|that) .*", re.I)
RESCHEDULE_RE = re.compile(r"\b(move|change|reschedule|postpone|push)\b.*\b(reminder|task|appointment|it)\b|"
                           r"\b(move|change|reschedule) (?:my|the|that) .*", re.I)
SNOOZE_RE = re.compile(r"\bsnooze\b", re.I)
CANCEL_PENDING_RE = re.compile(r"\b(cancel|forget it|never mind|nevermind|stop|no thanks|don'?t)\b", re.I)

TIME_PHRASES = re.compile(
    r"\b(?:today|tomorrow|tonight|this (?:morning|afternoon|evening)|next week|"
    r"next (?:monday|tuesday|wednesday|thursday|friday|saturday|sunday)|"
    r"(?:on\s+)?(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday)|"
    r"in\s+(?:a|an|half\s+an?|\d{1,3}|one|two|three|four|five|six|seven|eight|nine|ten|"
    r"eleven|twelve|twenty)\s+(?:minutes?|mins?|hours?|hrs?|days?)|"
    r"every\s+(?:day|morning|evening|afternoon|night|week|monday|tuesday|wednesday|thursday|friday|saturday|sunday)|"
    r"all[\s-]?day|whole day|"
    r"at\s+\d{1,2}(?::\d{2})?\s*(?:am|pm|o'?clock)?|"
    r"\d{1,2}(?::\d{2})?\s*(?:am|pm)|"
    r"(?:on\s+)?\d{1,2}(?:st|nd|rd|th)?\s+(?:january|february|march|april|may|june|july|august|"
    r"september|october|november|december)|"
    r"(?:january|february|march|april|may|june|july|august|september|october|november|december)\s+"
    r"\d{1,2}(?:st|nd|rd|th)?)", re.I)

STOPWORDS = {"the", "a", "an", "my", "about", "to", "for", "me", "remind", "reminder", "task", "please",
             "that", "this", "it", "is", "was", "i", "have", "has", "had", "with", "of", "in", "on", "at"}


def _tokens(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9']+", (text or "").lower()) if w not in STOPWORDS and len(w) > 2}


def _clean_action(raw: str) -> str:
    text = TIME_PHRASES.sub(" ", raw)
    text = re.sub(r"\b(?:please|for me|ok|okay|thanks|thank you)\b", " ", text, flags=re.I)
    text = re.sub(r"\s+", " ", text).strip(" .,!?-")
    if not text:
        return ""
    return text[0].upper() + text[1:]


def _fmt_due(task: dict[str, Any], tz: ZoneInfo) -> str:
    due = parse_iso(task.get("due_at_utc") or "")
    if not due:
        return "with no time set"
    local = due.astimezone(tz)
    if task.get("all_day"):
        return f"all day on {local:%A %d %B}"
    label = f"{local:%A %d %B} at {local:%I:%M %p}".replace(" 0", " ")
    if task.get("recurrence") == "daily":
        label += ", and every day after that"
    elif task.get("recurrence") == "weekly":
        label += ", and every week after that"
    return label


class ReminderAgent:
    def __init__(self, tools: ReminderTools, reminders, tz_name: str):
        self.tools = tools
        self.reminders = reminders
        self.tz_name = tz_name
        self.tz = ZoneInfo(tz_name)

    # -- pending actions ---------------------------------------------------
    def pending(self, session_id: str) -> dict[str, Any] | None:
        row = self.reminders.store.one("SELECT * FROM chat_pending WHERE session_id=?", (session_id,))
        if not row:
            return None
        try:
            payload = json.loads(row["payload_json"] or "{}")
        except Exception:
            payload = {}
        return {"kind": row["kind"], "payload": payload, "question": row["question"]}

    def set_pending(self, session_id: str, kind: str, payload: dict[str, Any], question: str) -> None:
        now = iso(utc_now())
        self.reminders.store.execute(
            "INSERT INTO chat_pending(session_id, kind, payload_json, question, created_at, updated_at)"
            " VALUES (?,?,?,?,?,?) ON CONFLICT(session_id) DO UPDATE SET kind=excluded.kind,"
            " payload_json=excluded.payload_json, question=excluded.question, updated_at=excluded.updated_at",
            (session_id, kind, json.dumps(payload, ensure_ascii=False), question, now, now))

    def clear_pending(self, session_id: str) -> None:
        self.reminders.store.execute("DELETE FROM chat_pending WHERE session_id=?", (session_id,))

    # -- helpers -----------------------------------------------------------
    def _find_task(self, text: str, user: dict[str, Any]) -> dict[str, Any] | None:
        words = _tokens(text)
        rows = [r for r in self.reminders.list_tasks(limit=200)
                if r["status"] in ("pending", "needs_scheduling", "snoozed", "delivered")]
        if not rows:
            return None
        best, best_score = None, 0.0
        for row in rows:
            title_words = _tokens(row["title"])
            if not title_words:
                continue
            overlap = len(words & title_words) / len(title_words)
            if overlap > best_score:
                best, best_score = row, overlap
        if best_score >= 0.34:
            return best
        # a single open reminder is unambiguous even with vague wording
        own = [r for r in rows if r.get("created_by_user") == user.get("user_id")]
        if len(own) == 1:
            return own[0]
        if len(rows) == 1:
            return rows[0]
        return None

    @staticmethod
    def _asked_date(text: str) -> str | None:
        low = text.lower()
        if "tomorrow" in low:
            return "tomorrow"
        if "today" in low or "tonight" in low:
            return "today"
        for day in WEEKDAYS:
            if day in low:
                return day
        return None

    def _list(self, text: str, user: dict[str, Any]) -> dict[str, Any]:
        now = utc_now().astimezone(self.tz)
        status = None
        date = None
        low = text.lower()
        if "complet" in low or "done" in low or "finished" in low:
            status = "completed"
            if "today" in low:
                date = now.date().isoformat()
        elif "tomorrow" in low:
            date = (now.date() + timedelta(days=1)).isoformat()
        elif "today" in low or "tonight" in low:
            date = now.date().isoformat()
        result = self.tools.list_reminders(user=user, status=status, date=date, limit=30)
        rows = result["reminders"]
        tool_calls = [{"name": "list_reminders", "arguments": {"status": status, "date": date},
                       "result_count": len(rows)}]
        if status == "completed":
            if not rows:
                return {"reply": "I could not find any completed reminders for today.", "tool_calls": tool_calls}
            lines = "\n".join(f"• {r['title']} — done" for r in rows[:8])
            return {"reply": f"Yes. These reminders are completed today:\n{lines}", "tool_calls": tool_calls}
        open_rows = [r for r in rows if r["status"] in ("pending", "snoozed", "delivered", "needs_scheduling")]
        if not open_rows:
            when = "tomorrow" if date == (now.date() + timedelta(days=1)).isoformat() else (
                "today" if date == now.date().isoformat() else "")
            return {"reply": f"You have no reminders {when}.".replace("  ", " ").strip(),
                    "tool_calls": tool_calls}
        lines = []
        for r in open_rows[:8]:
            state = " — still needs a time" if r["status"] == "needs_scheduling" else ""
            lines.append(f"• {r['title']} — {_fmt_due(r, self.tz)}{state}")
        return {"reply": "Here is what is planned:\n" + "\n".join(lines), "tool_calls": tool_calls}

    # -- main entry --------------------------------------------------------
    def handle(self, text: str, *, session_id: str, user: dict[str, Any]) -> dict[str, Any] | None:
        """Return a reply dict when the message was a reminder action, else None."""
        clean = (text or "").strip()
        if not clean:
            return None
        pending = self.pending(session_id)
        low = clean.lower()

        # 1a. A pending reschedule is waiting for its new time.
        if pending and pending["kind"] == "reschedule_reminder":
            if CANCEL_PENDING_RE.search(low) and not parse_time_only(clean, tz_name=self.tz_name):
                self.clear_pending(session_id)
                return {"reply": "No problem — I left that reminder as it was.", "tool_calls": []}
            due = parse_due(clean, tz_name=self.tz_name)
            if due.get("vague"):
                return {"reply": pending["question"], "tool_calls": [], "pending": pending}
            try:
                updated = self.tools.update_reminder(
                    user=user, task_id=pending["payload"]["task_id"],
                    due_date=due["due_at_local"][:10], due_time=due["due_at_local"][11:16])
            except ToolError as exc:
                return {"reply": f"I could not move that reminder: {exc}", "tool_calls": []}
            self.clear_pending(session_id)
            return {"reply": f"Moved \"{updated['title']}\" to {_fmt_due(updated, self.tz)}.",
                    "task": updated,
                    "tool_calls": [{"name": "update_reminder", "arguments": {"task_id": updated['task_id']}}]}

        # 1. A pending request is waiting for its missing detail.
        if pending and pending["kind"] == "create_reminder":
            payload = pending["payload"]
            if CANCEL_PENDING_RE.search(low) and not parse_time_only(clean, tz_name=self.tz_name):
                self.clear_pending(session_id)
                return {"reply": "No problem — I have not created that reminder.", "tool_calls": [],
                        "pending_cleared": True}
            time_part = parse_time_only(clean, tz_name=self.tz_name)
            new_date = self._asked_date(clean)
            if time_part or new_date:
                date = payload.get("due_date")
                if new_date == "tomorrow":
                    date = (utc_now().astimezone(self.tz).date() + timedelta(days=1)).isoformat()
                elif new_date == "today":
                    date = utc_now().astimezone(self.tz).date().isoformat()
                elif new_date and new_date in WEEKDAYS:
                    parsed = parse_due(new_date, tz_name=self.tz_name)
                    date = parsed.get("date") or (parsed.get("due_at_local") or "")[:10] or date
                if time_part and time_part.get("all_day"):
                    due_date, due_time, all_day = date, None, True
                else:
                    due_date = date
                    due_time = f"{time_part['hour']:02d}:{time_part['minute']:02d}" if time_part else None
                    all_day = False
                if due_date and (due_time or all_day):
                    try:
                        task = self.tools.create_reminder(
                            user=user, title=payload["title"], description=payload.get("description", ""),
                            due_date=due_date, due_time=due_time, all_day=all_day,
                            recurrence=payload.get("recurrence"), conversation_id=session_id)
                    except ToolError as exc:
                        return {"reply": f"I could not save that reminder: {exc}", "tool_calls": [
                            {"name": "create_reminder", "error": str(exc)}]}
                    self.clear_pending(session_id)
                    return {"reply": f"Done. I will remind you to {payload['title'].lower()} "
                                     f"{_fmt_due(task, self.tz)}.",
                            "tool_calls": [{"name": "create_reminder", "arguments": {"title": task["title"]},
                                            "result": {"task_id": task["task_id"], "due_at_local": task["due_at_local"]}}],
                            "task": task}
            return {"reply": pending["question"] or "What time should I remind you?", "tool_calls": [],
                    "pending": pending}

        # 2. New reminder request.
        m = CREATE_RE.search(clean)
        if m:
            raw_action = m.group("action")
            title = _clean_action(raw_action)
            if not title:
                return {"reply": "What should I remind you about?", "tool_calls": []}
            due = parse_due(clean, tz_name=self.tz_name)
            recurrence = due.get("recurrence")
            if due.get("vague"):
                date = due.get("date")
                payload = {"title": title, "due_date": date if due.get("date_matched") else None,
                           "description": "", "recurrence": recurrence}
                question = "What time should I remind you?"
                if due.get("date_matched") and date:
                    question = f"Sure. What time on {datetime.fromisoformat(date):%A %d %B}?"
                self.set_pending(session_id, "create_reminder", payload, question)
                return {"reply": question, "tool_calls": [], "pending": payload}
            try:
                task = self.tools.create_reminder(
                    user=user, title=title, due_date=(due["due_at_local"])[:10],
                    due_time=due["due_at_local"][11:16], all_day=due.get("all_day"),
                    recurrence=recurrence, conversation_id=session_id)
            except ToolError as exc:
                return {"reply": f"I could not save that reminder: {exc}", "tool_calls": [
                    {"name": "create_reminder", "error": str(exc)}]}
            self.clear_pending(session_id)
            return {"reply": f"Done. I will remind you to {title.lower()} {_fmt_due(task, self.tz)}.",
                    "tool_calls": [{"name": "create_reminder", "arguments": {"title": title},
                                    "result": {"task_id": task["task_id"], "due_at_local": task["due_at_local"]}}],
                    "task": task}


        # 4. Complete.
        if DONE_RE.search(clean):
            if "reminder" in low or "task" in low or "appointment" in low:
                task = self._find_task(clean, user)
                if task:
                    done = self.tools.complete_reminder(user=user, task_id=task["task_id"])
                    return {"reply": f"Marked \"{done['title']}\" as done.", "task": done,
                            "tool_calls": [{"name": "complete_reminder", "arguments": {"task_id": task["task_id"]}}]}
            # "I took my medicine" completes a matching medical reminder
            words = _tokens(clean)
            candidates = [r for r in self.reminders.list_tasks(limit=100)
                          if r["status"] in ("pending", "delivered", "snoozed")
                          and (words & _tokens(r["title"]))]
            if len(candidates) == 1:
                done = self.tools.complete_reminder(user=user, task_id=candidates[0]["task_id"])
                return {"reply": f"Good. I marked \"{done['title']}\" as done.", "task": done,
                        "tool_calls": [{"name": "complete_reminder", "arguments": {"task_id": done["task_id"]}}]}

        # 5. Cancel.
        if CANCEL_RE.search(clean):
            task = self._find_task(clean, user)
            if task:
                self.tools.delete_reminder(user=user, task_id=task["task_id"])
                return {"reply": f"I cancelled the reminder \"{task['title']}\".",
                        "tool_calls": [{"name": "delete_reminder", "arguments": {"task_id": task["task_id"]}}]}
            return {"reply": "I could not tell which reminder you mean. Which one should I cancel?",
                    "tool_calls": []}

        # 6. Snooze.
        if SNOOZE_RE.search(clean):
            task = self._find_task(clean, user)
            minutes = 10
            mm = re.search(r"(\d{1,3})\s*(?:min|minutes)", low)
            if mm:
                minutes = int(mm.group(1))
            if task:
                self.tools.snooze_reminder(user=user, task_id=task["task_id"], minutes=minutes)
                return {"reply": f"I will remind you about \"{task['title']}\" again in {minutes} minutes.",
                        "tool_calls": [{"name": "snooze_reminder",
                                        "arguments": {"task_id": task["task_id"], "minutes": minutes}}]}

        # 7. Reschedule.
        if RESCHEDULE_RE.search(clean):
            task = self._find_task(clean, user)
            due = parse_due(clean, tz_name=self.tz_name)
            if task and due.get("vague"):
                self.set_pending(session_id, "reschedule_reminder",
                                 {"task_id": task["task_id"], "title": task["title"]},
                                 "What day and time should I move it to?")
                return {"reply": "What day and time should I move it to?", "tool_calls": []}
            if task and not due.get("vague"):
                updated = self.tools.update_reminder(user=user, task_id=task["task_id"],
                                                     due_date=due["due_at_local"][:10],
                                                     due_time=due["due_at_local"][11:16])
                return {"reply": f"Moved \"{updated['title']}\" to {_fmt_due(updated, self.tz)}.",
                        "task": updated, "tool_calls": [{"name": "update_reminder",
                                                         "arguments": {"task_id": task["task_id"]}}]}
            return {"reply": "I could not tell which reminder you want to move. Which one is it?",
                    "tool_calls": []}

        # 8. List / questions about reminders (checked last so cancel/move/done win).
        if LIST_RE.search(clean) and not DONE_RE.search(clean):
            return self._list(clean, user)

        return None
