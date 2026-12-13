from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from comem.api import create_app


@pytest.fixture()
def client(svc):
    return TestClient(create_app(svc))


def admin_password(svc) -> str:
    path = svc.cfg.data_dir / "admin_credentials.txt"
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("password:"):
            return line.split(":", 1)[1].strip()
    raise AssertionError("admin password not found")


def login(client, svc, username="admin", password=None):
    r = client.post("/api/auth/login", json={"username": username,
                                             "password": password or admin_password(svc)})
    assert r.status_code == 200, r.text
    return {"Authorization": "Bearer " + r.json()["token"]}


def test_health_is_public(client):
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json()["module"] == "COMEM"


def test_dashboard_requires_login(client):
    assert client.get("/api/dashboard").status_code == 401


def test_capture_with_device_key_and_media(client, svc):
    r = client.post("/api/capture", files={"file": ("note.wav", b"RIFFfake", "audio/wav")},
                    data={"modality": "audio", "captured_at": "2026-12-13T10:00:00+05:30"},
                    headers={"X-Device-Key": svc.device_key})
    assert r.status_code == 200, r.text
    env = r.json()
    assert env["source_id"]
    headers = login(client, svc)
    media = client.get(f"/api/media/{env['source_id']}", headers=headers)
    assert media.status_code == 200
    assert media.content == b"RIFFfake"


def test_capture_rejected_without_key(client):
    r = client.post("/api/capture", files={"file": ("note.wav", b"x", "audio/wav")},
                    data={"modality": "audio", "captured_at": "2026-12-13T10:00:00+05:30"})
    assert r.status_code == 401


def test_capture_rejects_naive_timestamp(client, svc):
    r = client.post("/api/capture", files={"file": ("note.wav", b"x", "audio/wav")},
                    data={"modality": "audio", "captured_at": "2026-12-13T10:00:00"},
                    headers={"X-Device-Key": svc.device_key})
    assert r.status_code == 400


def test_role_enforcement(client, svc):
    headers = login(client, svc)
    r = client.post("/api/users", json={"username": "reader", "password": "password123",
                                        "role": "readonly"}, headers=headers)
    assert r.status_code == 200, r.text
    reader = login(client, svc, "reader", "password123")
    assert client.get("/api/dashboard", headers=reader).status_code == 200
    assert client.post("/api/tasks", json={"title": "x"}, headers=reader).status_code == 403


def test_ask_returns_contract(client, svc):
    headers = login(client, svc)
    r = client.post("/api/ask", json={"question": "Who visited me yesterday?"}, headers=headers)
    assert r.status_code == 200, r.text
    body = r.json()
    for key in ("spoken_answer", "caregiver_answer", "claims", "citations", "abstained"):
        assert key in body
    assert body["abstained"] is True


def test_family_message_becomes_source(client, svc):
    headers = login(client, svc)
    r = client.post("/api/family/messages", json={"text": "Please remind Ami about lunch."},
                    headers=headers)
    assert r.status_code == 200, r.text
    msg = r.json()
    assert msg["role"] == "caregiver"
    assert msg["source_id"]
    source = svc.store.one("SELECT modality FROM captures WHERE source_id=?", (msg["source_id"],))
    assert source["modality"] == "text"


def test_share_link_flow(client, svc):
    headers = login(client, svc)
    env = client.post("/api/capture", files={"file": ("p.jpg", b"JPEGdata", "image/jpeg")},
                      data={"modality": "photo", "captured_at": "2026-12-13T10:05:00+05:30"},
                      headers={"X-Device-Key": svc.device_key}).json()
    share = client.post("/api/share", json={"target_type": "source", "target_id": env["source_id"],
                                            "minutes": 5}, headers=headers)
    assert share.status_code == 200, share.text
    token = share.json()["token"]
    media = client.get(f"/api/share/{token}/media")
    assert media.status_code == 200
    assert media.content == b"JPEGdata"
    redeemed = client.get(f"/api/share/{token}")
    assert redeemed.status_code == 200


def test_unknown_person_naming_flow(client, svc):
    person = svc.registry.create_person("", "", status="unknown")
    headers = login(client, svc)
    r = client.post(f"/api/people/{person['person_id']}/rename",
                    json={"name": "Sarah", "relation": "daughter"}, headers=headers)
    assert r.status_code == 200
    assert r.json()["display_label"] == "Sarah (daughter)"


def test_dashboard_counts_today_in_local_timezone(client, svc):
    from datetime import datetime
    from zoneinfo import ZoneInfo

    headers = login(client, svc)
    now = datetime.now(ZoneInfo("Asia/Kolkata")).isoformat(timespec="seconds")
    client.post("/api/capture", files={"file": ("p.jpg", b"JPEGdata", "image/jpeg")},
                data={"modality": "photo", "captured_at": now},
                headers={"X-Device-Key": svc.device_key})
    client.post("/api/family/messages", json={"text": "Hello from family"}, headers=headers)
    dash = client.get("/api/dashboard", headers=headers).json()
    assert dash["today"] == now[:10]
    # The photo capture and the family text message each create an event today.
    assert len(dash["today_events"]) >= 1
    from comem.ids import parse_iso

    tz = ZoneInfo("Asia/Kolkata")
    assert all(parse_iso(e["occurred_at"]).astimezone(tz).date().isoformat() == dash["today"]
               for e in dash["today_events"])
    assert dash["family_messages_today"] == 1


def test_family_message_creates_reminder(client, svc):
    headers = login(client, svc)
    msg = client.post("/api/family/messages", headers=headers,
                      json={"text": "Please remind me to take my heart tablet at 9 in the morning"})
    assert msg.status_code == 200, msg.text
    task = msg.json()["task"]
    assert task and task["due_at_local"], task
    assert task["medical"] == 1 and task["status"] == "pending"


def test_text_note_groups_with_capture_across_offsets(client, svc):
    from datetime import datetime
    from zoneinfo import ZoneInfo

    headers = login(client, svc)
    now = datetime.now(ZoneInfo("Asia/Kolkata")).isoformat(timespec="seconds")
    photo = client.post("/api/capture", files={"file": ("p.jpg", b"JPEG", "image/jpeg")},
                        data={"modality": "photo", "captured_at": now},
                        headers={"X-Device-Key": svc.device_key}).json()
    note = client.post("/api/note", json={"question": "Remember the garden visit"},
                       headers=headers).json()
    assert note["saved"]["event_id"] == photo["event_id"]


def test_spoken_question_guard_rejects_conversation(client, svc):
    # The STT model itself is covered by the slow tests; here we check the guard logic.
    headers = login(client, svc)
    svc.live_stt.transcribe = lambda path, **kw: {
        "text": "Nick? Is that you at the door? I wasn't expecting you until Tuesday. " * 3,
        "language": "en", "elapsed_s": 0.1, "truncated": False}
    body = client.post("/api/ask/voice", files={"file": ("q.wav", b"RIFF", "audio/wav")},
                       headers=headers).json()
    assert body["abstained"] is True
    assert "one short question" in body["spoken_answer"]

    svc.live_stt.transcribe = lambda path, **kw: {"text": "Who visited me today?",
                                                  "language": "en", "elapsed_s": 0.1}
    body = client.post("/api/ask/voice", files={"file": ("q2.wav", b"RIFF", "audio/wav")},
                       headers=headers).json()
    assert body["question"] == "Who visited me today?"
    assert body["spoken_answer"]
