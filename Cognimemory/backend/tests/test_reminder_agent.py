"""Real database tests for the reminder tools, the agent and conversation storage."""
from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from comem.ids import iso, parse_iso, utc_now

TZ = ZoneInfo("Asia/Kolkata")


def user(svc, username="lakshmi"):
    row = svc.store.one("SELECT * FROM family_users WHERE username=?", (username,))
    if not row:
        created = svc.family.create_user(username, "Demo1234!", "patient", display_name=username.title())
        row = svc.store.one("SELECT * FROM family_users WHERE user_id=?", (created["user_id"],))
    d = dict(row)
    d["permissions"] = []
    return d


def ask(svc, u, text, session_id=None):
    return svc.chat.reply(text, session_id=session_id, user_id=u["user_id"], user=u)


def test_missing_time_asks_then_creates(svc):
    u = user(svc)
    first = ask(svc, u, "Remind me to meet my son tomorrow")
    assert "what time" in first["reply"].lower(), first["reply"]
    assert first["pending"] and first["pending"]["kind"] == "create_reminder"
    assert svc.store.one("SELECT 1 FROM tasks WHERE title='Meet my son'") is None

    second = ask(svc, u, "10 AM", session_id=first["session_id"])
    assert "done" in second["reply"].lower(), second["reply"]
    task = svc.store.one("SELECT * FROM tasks WHERE title='Meet my son'")
    assert task is not None
    due = parse_iso(task["due_at_local"])
    assert due.hour == 10 and due.minute == 0
    assert due.date() == (utc_now().astimezone(TZ).date() + timedelta(days=1))
    assert svc.store.one("SELECT 1 FROM chat_pending WHERE session_id=?", (first["session_id"],)) is None


def test_relative_and_absolute_times(svc):
    u = user(svc)
    before = utc_now()
    r = ask(svc, u, "Remind me to call Rahul in two hours")
    task = svc.store.one("SELECT * FROM tasks WHERE task_id=?", (r["task"]["task_id"],))
    due = parse_iso(task["due_at_utc"])
    assert timedelta(hours=1, minutes=50) < (due - before) < timedelta(hours=2, minutes=10)

    r2 = ask(svc, u, "Remind me to take my medicine at 8 PM")
    t2 = svc.store.one("SELECT * FROM tasks WHERE task_id=?", (r2["task"]["task_id"],))
    assert parse_iso(t2["due_at_local"]).hour == 20


def test_list_update_cancel_complete(svc):
    u = user(svc)
    created = ask(svc, u, "Remind me about my doctor appointment next Monday at 10 am")["task"]
    listed = ask(svc, u, "What reminders do I have?")
    assert created["title"].lower() in listed["reply"].lower()

    moved = ask(svc, u, "Move my doctor appointment reminder to Friday at 5 pm")
    task = svc.store.one("SELECT * FROM tasks WHERE task_id=?", (created["task_id"],))
    assert parse_iso(task["due_at_local"]).weekday() == 4 and parse_iso(task["due_at_local"]).hour == 17
    assert "moved" in moved["reply"].lower()

    done = ask(svc, u, "Mark my doctor appointment reminder as done")
    assert svc.reminders.get(created["task_id"])["status"] == "completed"
    assert "done" in done["reply"].lower()

    ask(svc, u, "Remind me to attend the family meeting tomorrow at 6 pm")
    cancelled = ask(svc, u, "Cancel my reminder about the family meeting")
    assert "cancel" in cancelled["reply"].lower()
    row = svc.store.one("SELECT status FROM tasks WHERE title='Attend the family meeting'")
    assert row["status"] == "cancelled"


def test_patient_completes_own_medical_reminder(svc):
    u = user(svc)
    ask(svc, u, "Remind me to take my medicine at 9 pm")
    r = ask(svc, u, "I took my medicine")
    assert "done" in r["reply"].lower()
    assert svc.store.one("SELECT status FROM tasks WHERE title='Take my medicine'")["status"] == "completed"


def test_recurring_reminder_creates_next_occurrence(svc):
    u = user(svc)
    r = ask(svc, u, "Remind me every morning to take my medicine")
    task = r["task"]
    assert task["recurrence"] == "daily"
    # force it due, then deliver
    svc.store.execute("UPDATE tasks SET due_at_utc=? WHERE task_id=?",
                      (iso(utc_now() - timedelta(minutes=1)), task["task_id"]))
    delivered = svc.reminders.deliver_due()
    assert any(d["task_id"] == task["task_id"] for d in delivered)
    rows = svc.store.query("SELECT * FROM tasks WHERE title=? ORDER BY created_at", (task["title"],))
    assert len(rows) == 2
    nxt = parse_iso(rows[-1]["due_at_utc"])
    assert nxt > utc_now()


def test_reminders_survive_restart(svc, cfg_path):
    from comem.db import Store
    from comem.reminders import ReminderService

    u = user(svc)
    task = ask(svc, u, "Remind me to water the plants tomorrow at 9 am")["task"]
    svc.store.close()
    reopened = Store(svc.cfg.db_path)
    again = ReminderService(svc.cfg, reopened).get(task["task_id"])
    assert again and again["title"] == "Water the plants"
    reopened.close()


def test_conversations_persist_and_can_be_managed(svc):
    u = user(svc)
    a = ask(svc, u, "Remind me to meet my son tomorrow")
    sid = a["session_id"]
    ask(svc, u, "What reminders do I have?", session_id=sid)
    history = svc.chat.history(sid)
    assert len(history) >= 4
    assert history[0]["role"] == "user"

    sessions = svc.chat.list_sessions(u["user_id"])
    assert any(s["session_id"] == sid for s in sessions)
    assert sessions[0]["title"]

    renamed = svc.chat.rename(sid, "Son visit plan")
    assert renamed["title"] == "Son visit plan"

    new = svc.chat.create_session(u["user_id"])
    assert new["session_id"] != sid
    svc.chat.delete(new["session_id"])
    assert svc.chat.session(new["session_id"]) is None
    assert svc.chat.session(sid) is not None


def test_pending_action_survives_navigation_and_other_sessions(svc):
    u = user(svc)
    first = ask(svc, u, "Remind me to meet my son tomorrow")
    sid = first["session_id"]
    # "navigate away": history is simply reloaded from the database
    reloaded = svc.chat.history(sid)
    assert reloaded[-1]["text"].startswith("Sure") or "what time" in reloaded[-1]["text"].lower()
    pending = svc.store.one("SELECT * FROM chat_pending WHERE session_id=?", (sid,))
    assert pending is not None
    second = ask(svc, u, "10 AM", session_id=sid)
    assert second["task"] is not None


def test_patient_cannot_change_another_members_reminder(svc):
    from comem.tools import ToolError

    patient = user(svc, "lakshmi")
    relative = svc.family.create_user("anu_test", "Demo1234!", "family", display_name="Anu")
    relative_row = dict(svc.store.one("SELECT * FROM family_users WHERE user_id=?", (relative["user_id"],)))
    task = ask(svc, relative_row, "Remind me to collect the prescription at 5 pm")["task"]
    try:
        svc.chat.tools.call("delete_reminder", {"task_id": task["task_id"]}, user=patient)
    except ToolError as exc:
        assert "belongs to another" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("a patient account was allowed to delete another member's reminder")
    # a caregiver with manage_tasks may still help with the owner's reminders
    done = svc.chat.tools.call("complete_reminder", {"task_id": task["task_id"]}, user=relative_row)
    assert done["status"] == "completed"
