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


def parse_due(text: str, now: datetime | None = None, tz_name: str = "Asia/Kolkata") -> dict[str, Any]:
    """Deterministic date/time parsing. Returns due info or {'vague': True}.

    Rules: a time-of-day must be explicit (or a period word); otherwise the task
    stays unscheduled. Date arithmetic is never done by a language model.
    """
    tz = ZoneInfo(tz_name)
    base = (now or datetime.now(tz)).astimezone(tz)
    low = text.lower()
    has_time = bool(TIME_RE.search(low)) or any(p in low for p in PERIOD_DEFAULTS)
    if not has_time:
        return {"vague": True, "reason": "no explicit time of day", "raw": text}

    # Hour and minute: an explicit clock time wins over a period word.
    hour = minute = None
    m = TIME_RE.search(low)
    if m:
        hour = int(m.group(1)) % 12
        if (m.group(3) or "").lower() == "pm":
            hour += 12
        minute = int(m.group(2) or 0)
        if not (0 <= hour <= 23 and 0 <= minute <= 59):
            return {"vague": True, "reason": "invalid clock time", "raw": text}
    else:
        for word, (h, mi) in PERIOD_DEFAULTS.items():
            if word in low:
                hour, minute = h, mi
                break

    # Day: explicit words first, then weekday names, then today.
    day = base.date()
    explicit_today = bool(re.search(r"\btoday\b", low))
    weekday = next((name for name in WEEKDAYS if re.search(rf"\b{name}\b", low)), None)
    if "tomorrow" in low:
        day = base.date() + timedelta(days=1)
    elif weekday:
        target = WEEKDAYS[weekday]
        delta = (target - base.weekday()) % 7
        if delta == 0:
            delta = 7
        day = base.date() + timedelta(days=delta)
    elif "next week" in low:
        day = base.date() + timedelta(days=7)

    parsed = datetime(day.year, day.month, day.day, hour or 0, minute or 0, tzinfo=tz)
    if parsed <= base and not weekday:
        if explicit_today:
            # "today at 5 pm" already passed: do not invent a new day silently
            return {"vague": True, "reason": "time already passed today", "raw": text}
        parsed += timedelta(days=1)  # a bare time already passed -> tomorrow

    recurrence = None
    if re.search(r"\bevery (day|morning|evening)\b", low):
        recurrence = "daily"

    return {
        "vague": False,
        "due_at_local": parsed.isoformat(timespec="seconds"),
        "due_at_utc": parsed.astimezone(ZoneInfo("UTC")).isoformat(timespec="seconds"),
        "timezone": tz_name,
        "recurrence": recurrence,
        "raw": text,
    }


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
                    responsible_person_id: str | None = None) -> dict[str, Any]:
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
            " source_utterance_id, source_text, confidence, medical, notes, created_at, updated_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (task_id, title, action, responsible_person_id,
             (due or {}).get("due_at_utc"), (due or {}).get("due_at_local"), self.tz_name,
             (due or {}).get("recurrence"), priority, status, created_by, created_by_user,
             source_event_id, source_utterance_id, source_text, 0.8 if due and not due.get("vague") else 0.5,
             1 if medical_flag else 0, notes, now, now),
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
                   "status", "notes", "responsible_person_id"}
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
                if self.on_delivered is not None:
                    try:
                        self.on_delivered(task)
                    except Exception:
                        pass  # a failed toast must never lose the reminder record
            delivered.append({"task_id": task["task_id"], "channel": channel, "status": status})
        return delivered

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
