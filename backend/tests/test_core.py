from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from comem import jobs
from comem.assistant import normalize
from comem.contracts import ContractError, validate
from comem.ids import parse_iso

TZ = ZoneInfo("Asia/Kolkata")


def capture_audio(svc, when="2026-12-13T10:00:00+05:30", data=b"RIFF-test-bytes", name="a.wav"):
    return svc.capture(device_id="phone-1", modality="audio", filename=name, data=data, captured_at=when)


def test_capture_envelope_and_duplicate(svc):
    env = capture_audio(svc)
    validate({k: v for k, v in env.items() if k != "event_id"}, "capture.created")
    assert env["source_id"].startswith("src_")
    assert env["media_path"].endswith(".wav")
    assert env["timezone"] == "Asia/Kolkata"
    again = capture_audio(svc, data=b"RIFF-test-bytes")
    assert again["source_id"] == env["source_id"]
    assert again["duplicate_of"] == env["source_id"]
    # the duplicate response carries response-only keys, so it is not the bare contract
    assert "event_id" in again


def test_capture_rejects_naive_timestamp(svc):
    with pytest.raises(ValueError):
        capture_audio(svc, when="2026-12-13T10:00:00")


def test_capture_rejects_unsafe_extension(svc):
    with pytest.raises(ValueError):
        capture_audio(svc, name="evil.exe")


def test_contract_rejects_bad_envelope():
    with pytest.raises(ContractError):
        validate({"schema_version": "1.0"}, "capture.created")


def test_event_grouping_window(svc):
    a = capture_audio(svc, when="2026-12-13T10:00:00+05:30", data=b"a")
    b = svc.capture(device_id="phone-1", modality="photo", filename="p.jpg", data=b"b",
                    captured_at="2026-12-13T10:04:00+05:30")
    c = capture_audio(svc, when="2026-12-13T11:30:00+05:30", data=b"c")
    assert a["event_id"] == b["event_id"]
    assert c["event_id"] != a["event_id"]


def test_registry_link_resolution_and_rename(svc):
    person = svc.registry.create_person("Ami", "self")
    link = svc.registry.link(person["person_id"], "voice", "p_ami", status="candidate")
    assert link["status"] == "candidate"
    assert svc.registry.resolve("voice", "p_ami") is None
    svc.registry.link(person["person_id"], "voice", "p_ami", status="confirmed")
    assert svc.registry.resolve("voice", "p_ami") == person["person_id"]
    svc.registry.rename(person["person_id"], "Ami K", "self")
    assert svc.registry.get(person["person_id"])["name"] == "Ami K"
    assert svc.registry.display_label(svc.registry.get(person["person_id"])) == "Ami K (self)"


def test_registry_merge_keeps_links(svc):
    a = svc.registry.create_person("Anil", "son")
    b = svc.registry.create_person("Anil ", "son")
    svc.registry.link(a["person_id"], "face", "p_face_1", status="candidate")
    svc.registry.merge(b["person_id"], a["person_id"])
    assert svc.registry.resolve("face", "p_face_1", confirmed_only=False) == a["person_id"]
    assert svc.registry.get(b["person_id"])["status"] == "blocked"


def test_parse_due_tomorrow_5pm_asia_kolkata():
    from comem.reminders import parse_due

    now = datetime(2026, 12, 13, 9, 0, tzinfo=TZ)
    due = parse_due("Remind me to call Anil tomorrow at 5 pm", now=now)
    assert not due["vague"]
    assert due["due_at_local"].startswith("2026-12-14T17:00")
    assert due["due_at_utc"].startswith("2026-12-14T11:30")


def test_parse_due_vague_stays_unscheduled():
    from comem.reminders import parse_due

    assert parse_due("call Anil sometime soon")["vague"] is True


def test_extract_commitment_rejects_hypothetical():
    from comem.reminders import extract_commitment

    assert extract_commitment("I need to call Anil tomorrow at 5 pm")
    assert extract_commitment("If I had time I might call Anil") is None


def test_medical_auto_reminder_needs_confirmation(svc):
    task = svc.reminders.from_utterance("I need to take my tablet at 8 pm", created_by="auto")
    assert task["status"] == "needs_scheduling"
    assert task["medical"] == 1


def test_duplicate_commitment_suppressed(svc):
    a = svc.reminders.from_utterance("Remind me to call Anil tomorrow at 5 pm")
    b = svc.reminders.from_utterance("Remind me to call Anil tomorrow at 5 pm")
    assert a["task_id"] == b["task_id"]


def test_delivery_and_acknowledgement(svc):
    due = {"vague": False, "due_at_local": "2026-12-13T09:00:00+05:30",
           "due_at_utc": "2026-12-13T03:30:00+00:00", "timezone": "Asia/Kolkata", "raw": "9 am"}
    task = svc.reminders.create_task(title="Call Anil", due=due, created_by="family")
    delivered = svc.reminders.deliver_due(now=datetime(2026, 12, 13, 9, 5, tzinfo=TZ))
    assert delivered and delivered[0]["status"] == "delivered"
    assert svc.reminders.get(task["task_id"])["status"] == "delivered"
    acked = svc.reminders.acknowledge(task["task_id"])
    assert acked["status"] == "completed"
    assert acked["ack_kind"] == "acknowledged"


def test_missed_reminder(svc):
    due = {"vague": False, "due_at_local": "2026-12-10T09:00:00+05:30",
           "due_at_utc": "2026-12-10T03:30:00+00:00", "timezone": "Asia/Kolkata", "raw": "9 am"}
    task = svc.reminders.create_task(title="Old task", due=due, created_by="family")
    svc.reminders.deliver_due(now=datetime(2026, 12, 13, 9, 0, tzinfo=TZ))
    assert svc.reminders.get(task["task_id"])["status"] == "missed"


def test_family_roles_and_share_expiry(svc):
    from comem.family import AuthError

    admin = svc.family.create_user("boss", "password123", "admin")
    fam = svc.family.create_user("sarah", "password123", "readonly")
    login = svc.family.login("sarah", "password123")
    user = svc.family.authenticate(login["token"])
    assert user["role"] == "readonly"
    with pytest.raises(AuthError):
        svc.family.require(user, "manage_tasks")
    svc.family.require(user, "view_timeline")
    share = svc.family.create_share(target_type="event", target_id="evt_x",
                                    user=svc.family.authenticate(svc.family.login("boss", "password123")["token"]),
                                    expires_minutes=0)
    with pytest.raises(AuthError):
        svc.family.redeem_share(share["token"])


def test_assistant_abstains_without_evidence(svc):
    answer = svc.assistant.ask("Who visited me yesterday?")
    assert answer["abstained"] is True
    assert answer["citations"] == []
    validate({k: answer[k] for k in ("schema_version", "answer_id", "question", "abstained",
                                     "spoken_answer", "caregiver_answer", "claims", "citations",
                                     "created_at")}, "memory.answer.completed")


def test_assistant_reminder_question_creates_task(svc):
    answer = svc.assistant.ask("Remind me to call Anil tomorrow at 5 pm")
    tasks = svc.reminders.list_tasks()
    assert tasks and tasks[0]["status"] == "pending"
    assert answer["intent"] == "reminder"
    assert "remind" in answer["spoken_answer"].lower()


def test_repeat_question_detection(svc):
    first = svc.assistant.ask("Where are my keys?")
    second = svc.assistant.ask("Where are my keys?")
    assert first["repeat_count"] == 1
    assert second["repeat_count"] == 2


def test_job_priority_and_idempotency(svc):
    low = jobs.enqueue(svc.store, "memory.background", {}, jobs.P4_MEDIA_UNDERSTANDING,
                       idempotency_key="k1", max_attempts=2)
    assert jobs.enqueue(svc.store, "memory.background", {}, jobs.P4_MEDIA_UNDERSTANDING,
                        idempotency_key="k1") == low
    high = jobs.enqueue(svc.store, "voice.process", {}, jobs.P0_LIVE)
    claimed = jobs.claim_next(svc.store, "w1")
    assert claimed["job_id"] == high
    jobs.complete(svc.store, high)
    claimed2 = jobs.claim_next(svc.store, "w1")
    assert claimed2["job_id"] == low
    jobs.fail(svc.store, low, "boom")
    assert svc.store.one("SELECT status FROM jobs WHERE job_id=?", (low,))["status"] == "queued"
    assert jobs.claim_next(svc.store, "w1")["job_id"] == low
    jobs.fail(svc.store, low, "boom again")
    assert svc.store.one("SELECT status FROM jobs WHERE job_id=?", (low,))["status"] == "failed"


def test_job_pause_resume(svc):
    job = jobs.enqueue(svc.store, "voice.process", {}, jobs.P4_MEDIA_UNDERSTANDING)
    jobs.pause(svc.store, job)
    assert jobs.claim_next(svc.store, "w1") is None
    jobs.resume(svc.store, job)
    assert jobs.claim_next(svc.store, "w1")["job_id"] == job


def test_live_gate_blocks_background(svc):
    seen = []
    assert not jobs.LIVE.active
    with jobs.LIVE:
        assert jobs.LIVE.active
        seen.append(jobs.LIVE.active)
    assert seen == [True]
    assert not jobs.LIVE.active


def test_answer_contract_rejects_missing_fields():
    with pytest.raises(ContractError):
        validate({"schema_version": "1.0"}, "memory.answer.completed")


def test_text_note_capture(svc):
    note = svc.gateway.save_text(text="I met Sarah today", role="patient")
    assert note["source_id"].startswith("src_")
    detail = svc.event_detail(note["event_id"])
    assert detail["sources"][0]["modality"] == "text"


def test_media_path_containment(svc):
    env = capture_audio(svc)
    assert svc.gateway.resolve_media(env["source_id"]).exists()
    svc.store.execute("UPDATE captures SET media_path='../../evil.wav' WHERE source_id=?",
                      (env["source_id"],))
    with pytest.raises(ValueError):
        svc.gateway.resolve_media(env["source_id"])
