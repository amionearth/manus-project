"""Commitment extraction, deterministic time parsing and the persistent reminder scheduler."""
from __future__ import annotations

import re
import threading
import time
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from . import jobs
from .config import Config
from .db import Store
from .ids import iso, new_id, parse_iso, utc_now

COMMITMENT_PATTERNS = [
    re.compile(r"\bremind me to (?P<action>.+)", re.I),
    re.compile(r"\bplease remind (?:\w+) to (?P<action>.+)", re.I),
    re.compile(r"\bi (?:need|have) to (?P<action>.+)", re.I),
    re.compile(r"\bi must (?P<action>.+)", re.I),
    re.compile(r"\bi(?:'ll| will) (?P<action>.+)", re.I),
    re.compile(r"\bdon'?t forget to (?P<action>.+)", re.I),
]
HYPOTHETICAL = re.compile(r"\b(if|suppose|imagine|might|maybe|used to|would have)\b", re.I)
MEDICAL = re.compile(r"\b(medicine|medication|tablet|pill|dose|dosage|injection|insulin)\b", re.I)
WEEKDAYS = {d: i for i, d in enumerate(["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"])}
PERIOD_DEFAULTS = {"morning": (9, 0), "afternoon": (14, 0), "evening": (18, 0), "tonight": (20, 0), "night": (20, 0)}
TIME_RE = re.compile(r"\b(?:at\s+)?(\d{1,2})(?::(\d{2}))?\s*(am|pm)\b", re.I)


class ReminderError(ValueError):
    pass


def extract_commitment(text: str) -> str | None:
    """Return the action phrase when the sentence is a clear commitment."""
    if HYPOTHETICAL.search(text):
        return None
    for pat in COMMITMENT_PATTERNS:
        m = pat.search(text)
        if m:
            action = m.group("action").strip(" .!?,")
            return action or None
    return None


NUMBERS = {w: i for i, w in enumerate(
    ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten",
     "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen",
     "nineteen", "twenty"], start=0)}
MONTHS = {m: i for i, m in enumerate(
    ["january", "february", "march", "april", "may", "june", "july", "august", "september",
     "october", "november", "december"], start=1)}
DATE_WORD_RE = re.compile(
    r"\b(?:on\s+)?(\d{1,2})(?:st|nd|rd|th)?\s+(january|february|march|april|may|june|july|august|"
    r"september|october|november|december)\b", re.I)
DATE_WORD_RE2 = re.compile(
    r"\b(january|february|march|april|may|june|july|august|september|october|november|december)\s+"
    r"(\d{1,2})(?:st|nd|rd|th)?\b", re.I)
REL_TIME_RE = re.compile(r"\bin\s+(a|an|half\s+an?|\d{1,3}|[a-z]+)\s+(minutes?|mins?|hours?|hrs?|days?)\b", re.I)


def _word_number(token: str) -> float | None:
    token = token.strip().lower()
    if token in ("a", "an"):
        return 1
    if token.startswith("half"):
        return 0.5
    if token.isdigit():
        return float(token)
    if token in NUMBERS:
        return float(NUMBERS[token])
    return None


def _extract_date(low: str, base: datetime):
    """Return (date, matched) for explicit day words, weekdays or written dates."""
    if "tomorrow" in low:
        return base.date() + timedelta(days=1), True
    if "day after tomorrow" in low:
        return base.date() + timedelta(days=2), True
    m = DATE_WORD_RE.search(low) or DATE_WORD_RE2.search(low)
    if m:
        groups = m.groups()
        day = int(groups[0]) if groups[0].isdigit() else int(groups[1])
        month_word = groups[1] if groups[0].isdigit() else groups[0]
        year = base.year
        try:
            candidate = datetime(year, MONTHS[month_word.lower()], day, tzinfo=base.tzinfo).date()
        except ValueError:
            return base.date(), False
        if candidate < base.date():
            candidate = candidate.replace(year=year + 1)
        return candidate, True
    weekday = next((name for name in WEEKDAYS if re.search(rf"\b{name}\b", low)), None)
    if weekday:
        target = WEEKDAYS[weekday]
        delta = (target - base.weekday()) % 7
        if delta == 0:
            delta = 7
        if re.search(rf"\bnext\s+{weekday}\b", low):
            delta += 7 if delta != 7 else 0
        return base.date() + timedelta(days=delta), True
    if "next week" in low:
        return base.date() + timedelta(days=7), True
    return base.date(), False


def parse_time_only(text: str, now: datetime | None = None, tz_name: str = "Asia/Kolkata") -> dict[str, Any] | None:
    """Parse just a clock time ("10 AM", "at 8", "half past nine", "noon") for a follow-up answer."""
    tz = ZoneInfo(tz_name)
    base = (now or datetime.now(tz)).astimezone(tz)
    low = text.lower().strip()
    if re.fullmatch(r"(yes|yeah|ok|okay|sure|all day|any time|whatever)[.! ]*", low):
        return {"all_day": True, "hour": 9, "minute": 0} if "all day" in low else None
    if "noon" in low:
        return {"hour": 12, "minute": 0}
    if "midnight" in low:
        return {"hour": 0, "minute": 0}
    if "all day" in low or "whole day" in low:
        return {"all_day": True, "hour": 9, "minute": 0}
    m = re.search(r"\bhalf\s+past\s+(\d{1,2}|[a-z]+)\b", low)
    if m:
        hour = _word_number(m.group(1))
        if hour is not None:
            return {"hour": int(hour) % 12, "minute": 30}
    m = TIME_RE.search(low)
    if m:
        hour = int(m.group(1)) % 12
        if (m.group(3) or "").lower() == "pm":
            hour += 12
        return {"hour": hour, "minute": int(m.group(2) or 0)}
    m = re.search(r"\b(?:at\s+)?(\d{1,2})(?::(\d{2}))?\s*(?:o'?clock|hours?|hrs?)?\s*$", low)
    if m and not re.search(r"\bin\s+\d+", low):
        hour = int(m.group(1))
        if 0 <= hour <= 23:
            return {"hour": hour, "minute": int(m.group(2) or 0)}
    for word, (h, mi) in PERIOD_DEFAULTS.items():
        if re.search(rf"\b{word}\b", low):
            return {"hour": h, "minute": mi}
    if re.search(r"\bmorning\b", low):
        return {"hour": 9, "minute": 0}
    m = re.search(r"\b(\d{1,2})\s*(?:o'?clock)\b", low)
    if m:
        return {"hour": int(m.group(1)) % 24, "minute": 0}
    return None


def parse_due(text: str, now: datetime | None = None, tz_name: str = "Asia/Kolkata") -> dict[str, Any]:
    """Deterministic date/time parsing. Returns due info or {'vague': True}.

    A reminder needs an explicit time of day unless the user asked for an
    all-day reminder; otherwise it stays unscheduled and the assistant asks.
    Date arithmetic is never done by a language model.
    """
    tz = ZoneInfo(tz_name)
    base = (now or datetime.now(tz)).astimezone(tz)
    low = text.lower()

    # Relative times: "in 2 hours", "in half an hour", "in 20 minutes".
    rel = REL_TIME_RE.search(low)
    if rel:
        amount = _word_number(rel.group(1))
        unit = rel.group(2).lower()
        if amount is not None:
            delta = timedelta(minutes=amount * 60) if unit.startswith("hour") or unit.startswith("hr") \
                else timedelta(days=amount) if unit.startswith("day") else timedelta(minutes=amount)
            parsed = base + delta
            return {
                "vague": False,
                "due_at_local": parsed.isoformat(timespec="seconds"),
                "due_at_utc": parsed.astimezone(ZoneInfo("UTC")).isoformat(timespec="seconds"),
                "timezone": tz_name,
                "recurrence": None,
                "all_day": False,
                "raw": text,
            }

    all_day = bool(re.search(r"\ball[\s-]?day\b|\bwhole day\b", low))
    day, date_matched = _extract_date(low, base)
    time_part = parse_time_only(text, now=now, tz_name=tz_name)
    if all_day and time_part is None:
        time_part = {"hour": 9, "minute": 0}

    if time_part is None:
        return {"vague": True, "reason": "no explicit time of day", "raw": text,
                "date": day.isoformat(), "date_matched": date_matched}

    parsed = datetime(day.year, day.month, day.day, time_part["hour"], time_part["minute"], tzinfo=tz)
    explicit_today = bool(re.search(r"\btoday\b", low))
    if parsed <= base and not date_matched:
        if explicit_today and not all_day:
            return {"vague": True, "reason": "time already passed today", "raw": text,
                    "date": day.isoformat(), "date_matched": False}
        parsed += timedelta(days=1)  # a bare time already passed -> tomorrow

    recurrence = None
    if re.search(r"\bevery (day|morning|evening|afternoon|night)\b", low):
        recurrence = "daily"
    elif re.search(r"\bevery week\b", low) or re.search(
            r"\bevery (monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b", low):
        recurrence = "weekly"

    return {
        "vague": False,
        "due_at_local": parsed.isoformat(timespec="seconds"),
        "due_at_utc": parsed.astimezone(ZoneInfo("UTC")).isoformat(timespec="seconds"),
        "timezone": tz_name,
        "recurrence": recurrence,
        "all_day": all_day,
        "raw": text,
    }


def next_occurrence(due_utc: str, recurrence: str) -> datetime | None:
    """Next due instant for a recurring reminder (daily/weekly)."""
    from .ids import parse_iso
    start = parse_iso(due_utc)
    if not start:
        return None
    step = timedelta(days=1) if recurrence == "daily" else timedelta(weeks=1) if recurrence == "weekly" else None
    if step is None:
        return None
    now = utc_now().astimezone(ZoneInfo("UTC"))
    nxt = start + step
    while nxt <= now:
        nxt += step
    return nxt


class ReminderService:
    def __init__(self, cfg: Config, store: Store):
        self.cfg = cfg
        self.store = store
        self.tz_name = str(cfg.get("reminders.default_timezone", cfg.timezone_name))
        self.tick_s = float(cfg.get("reminders.tick_seconds", 5))
        self.grace = int(cfg.get("reminders.missed_grace_minutes", 720))
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        # Called (from the scheduler thread) for each reminder actually shown.
        # The desktop app uses it to raise a tray notification; the web UI
        # reads the in-app feed instead.
        self.on_delivered: Any = None

    # -- creation --------------------------------------------------------
    def create_task(self, *, title: str, due: dict[str, Any] | None, created_by: str,
                    source_text: str = "", source_event_id: str | None = None,
                    source_utterance_id: str | None = None, created_by_user: str | None = None,
                    priority: int = 1, medical: bool | None = None,
                    responsible_person_id: str | None = None, description: str = "",
                    all_day: bool = False) -> dict[str, Any]:
        medical_flag = MEDICAL.search(source_text or title) is not None if medical is None else medical
        status = "pending" if due and not due.get("vague") else "needs_scheduling"
        if medical_flag and created_by == "auto":
            # Guardrail: never auto-schedule a medical reminder from speech alone.
            status = "needs_scheduling"
        task_id = new_id("task")
        now = iso(utc_now())
        notes = ""
        if medical_flag and created_by == "auto":
            notes = "medical reminder requires caregiver confirmation"
        action = (due or {}).get("action") or title
        self.store.execute(
            "INSERT INTO tasks(task_id, title, action, responsible_person_id, due_at_utc, due_at_local,"
            " timezone, recurrence, priority, status, created_by, created_by_user, source_event_id,"
            " source_utterance_id, source_text, confidence, medical, notes, created_at, updated_at,"
            " description, all_day)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (task_id, title, action, responsible_person_id,
             (due or {}).get("due_at_utc"), (due or {}).get("due_at_local"), self.tz_name,
             (due or {}).get("recurrence"), priority, status, created_by, created_by_user,
             source_event_id, source_utterance_id, source_text, 0.8 if due and not due.get("vague") else 0.5,
             1 if medical_flag else 0, notes, now, now, description,
             1 if (all_day or (due or {}).get("all_day")) else 0),
        )
        self.store.audit("task.created", user_id=created_by_user, object_type="task", object_id=task_id,
                         detail={"status": status, "created_by": created_by, "medical": medical_flag})
        return self.get(task_id)

    def from_utterance(self, text: str, *, event_id: str | None = None, utterance_id: str | None = None,
                       created_by: str = "auto", now: datetime | None = None,
                       created_by_user: str | None = None) -> dict[str, Any] | None:
        action = extract_commitment(text)
        if not action:
            return None
        existing = self.store.one(
            "SELECT * FROM tasks WHERE status IN ('pending','needs_scheduling') AND lower(action)=lower(?)"
            " AND created_at > ?", (action, iso(utc_now() - timedelta(hours=6))))
        if existing:
            self.store.audit("task.duplicate_suppressed", object_type="task", object_id=existing["task_id"],
                             detail={"text": text})
            return self.get(existing["task_id"])
        due = parse_due(text, now=now, tz_name=self.tz_name)
        due["action"] = action
        title = action[0].upper() + action[1:]
        return self.create_task(title=title, due=due, created_by=created_by, source_text=text,
                                source_event_id=event_id, source_utterance_id=utterance_id,
                                created_by_user=created_by_user)

    def get(self, task_id: str) -> dict[str, Any] | None:
        row = self.store.one("SELECT * FROM tasks WHERE task_id=?", (task_id,))
        return dict(row) if row else None

    def update(self, task_id: str, *, actor: str | None = None, **fields: Any) -> dict[str, Any]:
        allowed = {"title", "due_at_utc", "due_at_local", "timezone", "recurrence", "priority",
                   "status", "notes", "responsible_person_id", "description", "all_day"}
        sets, params = [], []
        for key, value in fields.items():
            if key not in allowed:
                raise ReminderError(f"field not editable: {key}")
            sets.append(f"{key}=?")
            params.append(value)
        if not sets:
            return self.get(task_id) or {}
        params += [iso(utc_now()), task_id]
        self.store.execute(f"UPDATE tasks SET {', '.join(sets)}, updated_at=? WHERE task_id=?", params)
        self.store.audit("task.updated", user_id=actor, object_type="task", object_id=task_id,
                         detail={k: v for k, v in fields.items()})
        return self.get(task_id) or {}

    def acknowledge(self, task_id: str, kind: str = "acknowledged", *, actor: str | None = None) -> dict[str, Any]:
        if kind not in ("acknowledged", "dismissed"):
            raise ReminderError("kind must be acknowledged or dismissed")
        now = iso(utc_now())
        self.store.execute(
            "UPDATE tasks SET status=?, acked_at=?, ack_kind=?, updated_at=? WHERE task_id=?",
            ("completed" if kind == "acknowledged" else "dismissed", now, kind, now, task_id))
        self.store.audit("task.acknowledged", user_id=actor, object_type="task", object_id=task_id,
                         detail={"kind": kind, "note": "acknowledgement is not proof of the action"})
        return self.get(task_id) or {}

    def snooze(self, task_id: str, minutes: int = 10, *, actor: str | None = None) -> dict[str, Any]:
        until = utc_now() + timedelta(minutes=minutes)
        self.store.execute(
            "UPDATE tasks SET status='snoozed', snoozed_until=?, updated_at=? WHERE task_id=?",
            (iso(until), iso(utc_now()), task_id))
        self.store.audit("task.snoozed", user_id=actor, object_type="task", object_id=task_id,
                         detail={"minutes": minutes})
        return self.get(task_id) or {}

    def cancel(self, task_id: str, *, actor: str | None = None) -> dict[str, Any]:
        if not self.get(task_id):
            raise ReminderError(f"unknown reminder {task_id}")
        self.store.execute("UPDATE tasks SET status='cancelled', updated_at=? WHERE task_id=?",
                           (iso(utc_now()), task_id))
        self.store.audit("task.cancelled", user_id=actor, object_type="task", object_id=task_id)
        return self.get(task_id) or {}

    def complete(self, task_id: str, *, actor: str | None = None) -> dict[str, Any]:
        return self.acknowledge(task_id, "acknowledged", actor=actor)

    def reschedule(self, task_id: str, due: dict[str, Any], *, actor: str | None = None) -> dict[str, Any]:
        if due.get("vague"):
            raise ReminderError("the new time is not specific enough")
        return self.update(task_id, actor=actor, due_at_utc=due["due_at_utc"], due_at_local=due["due_at_local"],
                           timezone=due.get("timezone", self.tz_name), status="pending",
                           all_day=1 if due.get("all_day") else 0)

    def list_tasks(self, *, status: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        sql = "SELECT * FROM tasks"
        params: list[Any] = []
        if status:
            sql += " WHERE status=?"
            params.append(status)
        sql += " ORDER BY COALESCE(due_at_utc, '9999') ASC, created_at DESC LIMIT ?"
        params.append(limit)
        return [dict(r) for r in self.store.query(sql, params)]

    # -- delivery --------------------------------------------------------
    def due_now(self, now: datetime | None = None) -> list[dict[str, Any]]:
        now_utc = (now or utc_now()).astimezone(ZoneInfo("UTC"))
        # Compare parsed instants, not strings: stored values may carry
        # microseconds, and lexical comparison would miss them.
        never = datetime.max.replace(tzinfo=ZoneInfo("UTC"))
        rows = self.store.query(
            "SELECT * FROM tasks WHERE status='pending' AND due_at_utc IS NOT NULL")
        due = [dict(r) for r in rows
               if (parse_iso(r["due_at_utc"]) or never) <= now_utc]
        snoozed = self.store.query(
            "SELECT * FROM tasks WHERE status='snoozed' AND snoozed_until IS NOT NULL")
        for row in snoozed:
            if (parse_iso(row["snoozed_until"]) or never) > now_utc:
                continue
            self.store.execute("UPDATE tasks SET status='pending' WHERE task_id=?", (row["task_id"],))
            due.append(dict(self.store.one("SELECT * FROM tasks WHERE task_id=?", (row["task_id"],))))
        return due

    def deliver_due(self, now: datetime | None = None) -> list[dict[str, Any]]:
        delivered = []
        now_utc = (now or utc_now()).astimezone(ZoneInfo("UTC"))
        for task in self.due_now(now_utc):
            due_dt = parse_iso(task["due_at_utc"])
            late_min = (now_utc - due_dt).total_seconds() / 60 if due_dt else 0
            if late_min > self.grace:
                self.store.execute("UPDATE tasks SET status='missed', updated_at=? WHERE task_id=?",
                                   (iso(utc_now()), task["task_id"]))
                self._log_delivery(task, "missed", "in_app", f"more than {self.grace} min late")
                continue
            channel, status, detail = self._notify(task)
            self._log_delivery(task, status, channel, detail)
            if status == "delivered":
                self.store.execute("UPDATE tasks SET status='delivered', updated_at=? WHERE task_id=?",
                                   (iso(utc_now()), task["task_id"]))
                self._schedule_next(task)
                if self.on_delivered is not None:
                    try:
                        self.on_delivered(task)
                    except Exception:
                        pass  # a failed toast must never lose the reminder record
            delivered.append({"task_id": task["task_id"], "channel": channel, "status": status})
        return delivered

    def _schedule_next(self, task: dict[str, Any]) -> None:
        """A recurring reminder gets a fresh row for its next occurrence."""
        recurrence = task.get("recurrence")
        if not recurrence or not task.get("due_at_utc"):
            return
        nxt = next_occurrence(task["due_at_utc"], recurrence)
        if not nxt:
            return
        tz = ZoneInfo(task.get("timezone") or self.tz_name)
        local = nxt.astimezone(tz)
        self.store.execute(
            "INSERT INTO tasks(task_id, title, action, responsible_person_id, due_at_utc, due_at_local,"
            " timezone, recurrence, priority, status, created_by, created_by_user, source_text,"
            " confidence, medical, notes, created_at, updated_at, description, all_day)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (new_id("task"), task["title"], task.get("action") or "", task.get("responsible_person_id"),
             nxt.isoformat(timespec="seconds"), local.isoformat(timespec="seconds"),
             task.get("timezone") or self.tz_name, recurrence, task.get("priority") or 1, "pending",
             task.get("created_by") or "user", task.get("created_by_user"), task.get("source_text") or "",
             0.8, task.get("medical") or 0, (task.get("notes") or "") + "\n(next occurrence)",
             iso(utc_now()), iso(utc_now()), task.get("description") or "", task.get("all_day") or 0))
        self.store.audit("task.recurred", object_type="task", object_id=task["task_id"],
                         detail={"next": nxt.isoformat()})

    def _log_delivery(self, task: dict[str, Any], status: str, channel: str, detail: str) -> None:
        self.store.execute(
            "INSERT INTO task_deliveries(delivery_id, task_id, due_at, delivered_at, channel, status, detail)"
            " VALUES (?,?,?,?,?,?,?)",
            (new_id("reminder"), task["task_id"], task["due_at_utc"], iso(utc_now()), channel, status, detail))
        self.store.audit("reminder.delivery", object_type="task", object_id=task["task_id"],
                         detail={"status": status, "channel": channel})

    def _notify(self, task: dict[str, Any]) -> tuple[str, str, str]:
        """Try a Windows toast; the in-app feed always receives the reminder."""
        try:
            from winotify import Notification  # type: ignore

            toast = Notification(app_id="COMEM", title="Reminder", msg=task["title"])
            toast.show()
            return "windows_toast", "delivered", "toast shown"
        except Exception as exc:
            return "in_app", "delivered", f"in-app only ({type(exc).__name__}: {exc})"

    def run_forever(self) -> None:
        while not self._stop.wait(self.tick_s):
            if jobs.LIVE.active:
                continue  # live requests always win, even over reminders for a moment
            try:
                self.deliver_due()
            except Exception:
                pass

    def start(self) -> None:
        self._stop.clear()
        self._thread = threading.Thread(target=self.run_forever, name="comem-reminders", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=3)
