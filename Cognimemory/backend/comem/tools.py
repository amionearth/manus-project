"""Agent tools: real, validated reminder operations on the Cognimemory database.

Every tool has a JSON schema, validates its input, enforces permissions from
ROLE_PERMISSIONS and writes through ReminderService, so the AI and the
Tasks & Reminders page use exactly the same records.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Callable
from zoneinfo import ZoneInfo

from .family import ROLE_PERMISSIONS
from .ids import iso, parse_iso, utc_now
from .reminders import ReminderError, ReminderService, parse_due


class ToolError(ValueError):
    """Raised when a tool call cannot be executed; the message is shown to the user."""


REMINDER_SCHEMAS: list[dict[str, Any]] = [
    {
        "name": "create_reminder",
        "description": "Create a reminder that is saved in the database and shown on Tasks & Reminders.",
        "parameters": {
            "type": "object",
            "required": ["title"],
            "properties": {
                "title": {"type": "string", "description": "Short action, e.g. 'Meet my son'"},
                "description": {"type": "string"},
                "due_date": {"type": "string", "description": "ISO date YYYY-MM-DD"},
                "due_time": {"type": "string", "description": "24h clock HH:MM"},
                "timezone": {"type": "string"},
                "all_day": {"type": "boolean"},
                "recurrence": {"type": "string", "enum": ["daily", "weekly"]},
                "conversation_id": {"type": "string"},
            },
        },
    },
    {
        "name": "list_reminders",
        "description": "List saved reminders, optionally filtered by status or a date range.",
        "parameters": {
            "type": "object",
            "properties": {
                "status": {"type": "string"},
                "date": {"type": "string", "description": "ISO date; only reminders due that day"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 200},
            },
        },
    },
    {
        "name": "get_reminder",
        "description": "Read one reminder by its id.",
        "parameters": {"type": "object", "required": ["task_id"], "properties": {"task_id": {"type": "string"}}},
    },
    {
        "name": "update_reminder",
        "description": "Change a reminder's title, description, time, recurrence or status.",
        "parameters": {
            "type": "object",
            "required": ["task_id"],
            "properties": {
                "task_id": {"type": "string"},
                "title": {"type": "string"},
                "description": {"type": "string"},
                "due_date": {"type": "string"},
                "due_time": {"type": "string"},
                "all_day": {"type": "boolean"},
                "recurrence": {"type": "string", "enum": ["daily", "weekly", "none"]},
                "status": {"type": "string"},
            },
        },
    },
    {
        "name": "delete_reminder",
        "description": "Cancel (soft delete) a reminder.",
        "parameters": {"type": "object", "required": ["task_id"], "properties": {"task_id": {"type": "string"}}},
    },
    {
        "name": "complete_reminder",
        "description": "Mark a reminder as done.",
        "parameters": {"type": "object", "required": ["task_id"], "properties": {"task_id": {"type": "string"}}},
    },
    {
        "name": "snooze_reminder",
        "description": "Remind again after N minutes.",
        "parameters": {
            "type": "object",
            "required": ["task_id"],
            "properties": {"task_id": {"type": "string"}, "minutes": {"type": "integer", "minimum": 1, "maximum": 1440}},
        },
    },
]

TOOL_NAMES = [s["name"] for s in REMINDER_SCHEMAS]


class ReminderTools:
    """Executes reminder tools for the agent."""

    def __init__(self, reminders: ReminderService):
        self.reminders = reminders
        self.tz_name = reminders.tz_name
        self._handlers: dict[str, Callable[..., dict[str, Any]]] = {
            "create_reminder": self.create_reminder,
            "list_reminders": self.list_reminders,
            "get_reminder": self.get_reminder,
            "update_reminder": self.update_reminder,
            "delete_reminder": self.delete_reminder,
            "complete_reminder": self.complete_reminder,
            "snooze_reminder": self.snooze_reminder,
        }

    # -- dispatch ---------------------------------------------------------
    def call(self, name: str, args: dict[str, Any], *, user: dict[str, Any]) -> dict[str, Any]:
        handler = self._handlers.get(name)
        if handler is None:
            raise ToolError(f"unknown tool: {name}")
        permissions = set(ROLE_PERMISSIONS.get(user.get("role", ""), set()))
        if "ask_memory" not in permissions:
            raise ToolError("Your account is not allowed to use the assistant's reminder tools.")
        try:
            return handler(**args, user=user)
        except TypeError as exc:
            raise ToolError(f"{name}: invalid arguments ({exc})") from exc
        except ReminderError as exc:
            raise ToolError(str(exc)) from exc

    # -- helpers ----------------------------------------------------------
    def _check_owner(self, task: dict[str, Any], user: dict[str, Any]) -> None:
        permissions = set(ROLE_PERMISSIONS.get(user.get("role", ""), set()))
        if "manage_tasks" in permissions:
            return
        if task.get("created_by_user") != user.get("user_id"):
            raise ToolError("That reminder belongs to another family member, so it cannot be changed here.")

    def _build_due(self, due_date: str | None, due_time: str | None, all_day: bool | None,
                   timezone: str | None, text: str = "") -> dict[str, Any]:
        tz_name = timezone or self.tz_name
        try:
            tz = ZoneInfo(tz_name)
        except Exception as exc:
            raise ToolError(f"unknown timezone: {tz_name}") from exc
        if not due_date and not due_time:
            return {"vague": True, "reason": "no time given", "raw": text}
        if not due_date:
            # a bare time means today, or tomorrow when it has already passed
            parsed = parse_due(f"{due_time} {text}", tz_name=tz_name)
            if parsed.get("vague"):
                raise ToolError("Please give a full date and time for the reminder.")
            return parsed
        day = datetime.fromisoformat(due_date).date()
        if due_time:
            hour, minute = (int(x) for x in due_time.split(":"))
        elif all_day:
            hour, minute = 9, 0
        else:
            raise ToolError("Please give a time for the reminder, or set all_day.")
        local = datetime(day.year, day.month, day.day, hour, minute, tzinfo=tz)
        return {
            "vague": False,
            "due_at_local": local.isoformat(timespec="seconds"),
            "due_at_utc": local.astimezone(ZoneInfo("UTC")).isoformat(timespec="seconds"),
            "timezone": tz_name,
            "recurrence": None,
            "all_day": bool(all_day),
            "raw": text,
        }

    # -- tools ------------------------------------------------------------
    def create_reminder(self, *, user: dict[str, Any], title: str = "", description: str = "",
                        due_date: str | None = None, due_time: str | None = None,
                        timezone: str | None = None, all_day: bool | None = None,
                        recurrence: str | None = None, conversation_id: str | None = None,
                        **extra: Any) -> dict[str, Any]:
        title = (title or "").strip()
        if not title:
            raise ToolError("A reminder needs a short title.")
        if len(title) > 160:
            title = title[:160]
        due = self._build_due(due_date, due_time, all_day, timezone, text=title)
        if recurrence:
            due["recurrence"] = recurrence
        task = self.reminders.create_task(
            title=title, due=due, created_by="user", created_by_user=user.get("user_id"),
            source_text=f"created by {user.get('username', 'user')} in the assistant"
                        + (f" (conversation {conversation_id})" if conversation_id else ""),
            description=description or "", all_day=bool(all_day or due.get("all_day")),
        )
        if not task:
            raise ToolError("The reminder could not be saved.")
        return task

    def list_reminders(self, *, user: dict[str, Any], status: str | None = None,
                       date: str | None = None, limit: int = 50, **extra: Any) -> dict[str, Any]:
        rows = self.reminders.list_tasks(status=status or None, limit=max(1, min(int(limit or 50), 200)))
        if date:
            rows = [r for r in rows if (r.get("due_at_local") or "").startswith(date)]
        return {"reminders": rows, "count": len(rows)}

    def get_reminder(self, *, user: dict[str, Any], task_id: str = "", **extra: Any) -> dict[str, Any]:
        task = self.reminders.get(task_id)
        if not task:
            raise ToolError("That reminder does not exist.")
        return task

    def update_reminder(self, *, user: dict[str, Any], task_id: str = "", title: str | None = None,
                        description: str | None = None, due_date: str | None = None,
                        due_time: str | None = None, all_day: bool | None = None,
                        recurrence: str | None = None, status: str | None = None,
                        **extra: Any) -> dict[str, Any]:
        task = self.reminders.get(task_id)
        if not task:
            raise ToolError("That reminder does not exist.")
        self._check_owner(task, user)
        fields: dict[str, Any] = {}
        if title:
            fields["title"] = title.strip()[:160]
        if description is not None:
            fields["description"] = description
        if recurrence:
            fields["recurrence"] = None if recurrence == "none" else recurrence
        if all_day is not None:
            fields["all_day"] = 1 if all_day else 0
        if due_date or due_time:
            old_local = task.get("due_at_local") or ""
            due = self._build_due(due_date or old_local[:10] or None, due_time or None,
                                  all_day, task.get("timezone"), text=title or task.get("title", ""))
            fields.update({"due_at_utc": due["due_at_utc"], "due_at_local": due["due_at_local"],
                           "timezone": due["timezone"]})
            if not due.get("vague"):
                fields["status"] = "pending"
        if status:
            if status not in {"pending", "completed", "cancelled", "needs_scheduling"}:
                raise ToolError(f"status not allowed: {status}")
            fields["status"] = status
        if not fields:
            return task
        return self.reminders.update(task_id, actor=user.get("user_id"), **fields)

    def delete_reminder(self, *, user: dict[str, Any], task_id: str = "", **extra: Any) -> dict[str, Any]:
        task = self.reminders.get(task_id)
        if not task:
            raise ToolError("That reminder does not exist.")
        self._check_owner(task, user)
        return self.reminders.cancel(task_id, actor=user.get("user_id"))

    def complete_reminder(self, *, user: dict[str, Any], task_id: str = "", **extra: Any) -> dict[str, Any]:
        task = self.reminders.get(task_id)
        if not task:
            raise ToolError("That reminder does not exist.")
        self._check_owner(task, user)
        return self.reminders.complete(task_id, actor=user.get("user_id"))

    def snooze_reminder(self, *, user: dict[str, Any], task_id: str = "", minutes: int = 10,
                        **extra: Any) -> dict[str, Any]:
        task = self.reminders.get(task_id)
        if not task:
            raise ToolError("That reminder does not exist.")
        self._check_owner(task, user)
        return self.reminders.snooze(task_id, minutes=max(1, min(int(minutes or 10), 1440)),
                                     actor=user.get("user_id"))


def due_for_tests(task: dict[str, Any]) -> datetime | None:
    return parse_iso(task.get("due_at_utc") or "")


__all__ = ["ReminderTools", "ToolError", "REMINDER_SCHEMAS", "TOOL_NAMES"]
