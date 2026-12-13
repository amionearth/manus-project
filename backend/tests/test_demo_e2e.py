"""Full acceptance scenario through the HTTP API with the real models.

Enable with RUN_SLOW=1. Uses a temporary database and real voice/face/memory
models; nothing is mocked and no fixture answers are hardcoded.
"""
from __future__ import annotations

import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(os.environ.get("RUN_SLOW") != "1", reason="set RUN_SLOW=1 for real-model tests")

ROOT = Path(__file__).resolve().parent.parent
MODULES = ROOT.parent / "ai"
AUDIO = MODULES / "voice-system" / "tests" / "audio" / "convo_ami_nik.wav"
PHOTO = MODULES / "face_identifier" / "captures" / "capture_20261212_224003_620878.jpg"
IST = timezone(timedelta(hours=5, minutes=30))


def run_jobs(svc, timeout: float = 600) -> list[str]:
    """Drain the queue synchronously, exactly like a worker would."""
    from comem import jobs as jobmod

    seen, start = [], time.time()
    while time.time() - start < timeout:
        job = jobmod.claim_next(svc.store, "e2e-worker")
        if not job:
            pending = svc.store.one(
                "SELECT COUNT(*) AS n FROM jobs WHERE status IN ('queued','running','retry')")
            if pending["n"] == 0:
                return seen
            time.sleep(0.3)
            continue
        seen.append(job["job_type"])
        svc.pool._run(job)
        row = svc.store.one("SELECT status, error FROM jobs WHERE job_id=?", (job["job_id"],))
        assert row["status"] == "completed", f"{job['job_type']} failed: {row['error']}"
    raise AssertionError("jobs did not finish")


def login(client, svc) -> dict:
    password = None
    cred = svc.cfg.data_dir / "admin_credentials.txt"
    for line in cred.read_text(encoding="utf-8").splitlines():
        if line.lower().startswith("password:"):
            password = line.split(":", 1)[1].strip()
    r = client.post("/api/auth/login", json={"username": "admin", "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def capture(client, headers, path: Path, modality: str, when: str):
    with open(path, "rb") as fh:
        return client.post("/api/capture", files={"file": (path.name, fh)},
                           data={"modality": modality, "captured_at": when,
                                 "device_id": "e2e-phone"}, headers=headers)


def test_full_demo_scenario(tmp_path):
    if not AUDIO.exists() or not PHOTO.exists():
        pytest.skip("sample media not present")
    from fastapi.testclient import TestClient
    from comem.api import create_app
    from comem.service import ComemService
    from conftest import write_config

    svc = ComemService(write_config(tmp_path, enable_modules=True), start_background=False)
    client = TestClient(create_app(svc))
    try:
        health = client.get("/api/health").json()
        assert health["module"] == "COMEM"
        headers = login(client, svc)
        device_key = client.get("/api/models", headers=headers).json()["device_key"]

        base = datetime.now(IST)
        # -- capture through the phone-style device key --------------------
        r = capture(client, {"X-Device-Key": device_key}, AUDIO, "audio",
                    base.isoformat(timespec="seconds"))
        assert r.status_code == 200, r.text
        audio = r.json()
        stranger = TestClient(create_app(svc))  # no session cookie
        assert stranger.post("/api/capture", files={"file": ("x.wav", b"a")},
                             data={"modality": "audio",
                                   "captured_at": base.isoformat()}).status_code == 401
        if os.environ.get("COMEM_E2E_PHOTO", "1") == "1":
            r = capture(client, {"X-Device-Key": device_key}, PHOTO, "photo",
                        (base + timedelta(minutes=1)).isoformat(timespec="seconds"))
            photo = r.json()
            assert photo["event_id"] == audio["event_id"], "photo should group into the same event"

        # -- real processing ------------------------------------------------
        run_jobs(svc)

        ev = client.get(f"/api/events/{audio['event_id']}", headers=headers).json()
        assert ev["utterances"], "no utterances stored"
        assert any("ami" in (u["display_label"] or "").lower() for u in ev["utterances"])
        print("EVENT:", ev["title"], "|", len(ev["utterances"]), "utterances |", ev["summary"][:200])

        # -- caregiver merges and confirms links ---------------------------
        people = client.get("/api/people", headers=headers).json()
        print("PEOPLE:", [(p["name"], p["status"], [(l["module"], l["status"]) for l in p["links"]])
                          for p in people])
        ami = next(p for p in people if p["name"].lower() == "ami")
        for dup in [p for p in people if p["name"].lower() == "ami" and p["person_id"] != ami["person_id"]]:
            assert client.post(f"/api/people/{ami['person_id']}/merge/{dup['person_id']}",
                               headers=headers).status_code == 200
        for p in client.get("/api/people", headers=headers).json():
            for link in p["links"]:
                if link["status"] == "candidate":
                    client.post(f"/api/links/{link['link_id']}/confirm", headers=headers)
        profile = client.get(f"/api/people/{ami['person_id']}", headers=headers).json()
        assert {l["module"] for l in profile["links"] if l["status"] == "confirmed"} >= {"voice"}

        # -- memory questions ----------------------------------------------
        answers = {}
        for q in ("Who visited me today?", "What did we talk about?"):
            body = client.post("/api/ask", json={"question": q}, headers=headers).json()
            answers[q] = body
            print("Q:", q, "\nA:", body["spoken_answer"], "\ncitations:", body["citations"])
            assert body["spoken_answer"]
            assert body["contract"] == "memory.answer.completed/v1"
        assert not answers["Who visited me today?"]["abstained"]

        # -- reminder from family message ----------------------------------
        msg = client.post("/api/family/messages", headers=headers, json={
            "text": "Please remind me to take my blood pressure tablet tomorrow at 9 in the morning"})
        assert msg.status_code == 200
        task = msg.json()["task"]
        assert task and task["due_at_utc"], task
        print("TASK:", task["title"], "| due:", task["due_at_local"], "| status:", task["status"])
        assert task["medical"] == 1
        assert task["status"] == "pending"  # human instruction, not speech auto-detected
        tid = task["task_id"]
        assert client.post(f"/api/tasks/{tid}/snooze", json={"minutes": 10},
                           headers=headers).status_code == 200
        assert client.post(f"/api/tasks/{tid}/ack", json={"kind": "acknowledged"},
                           headers=headers).json()["status"] == "completed"

        # -- expiring share link, redeemed without login --------------------
        share = client.post("/api/share", headers=headers, json={
            "target_type": "source", "target_id": audio["source_id"], "minutes": 30}).json()
        anon = TestClient(create_app(svc))
        red = anon.get(f"/api/share/{share['token']}")
        assert red.status_code == 200
        media = anon.get(f"/api/share/{share['token']}/media")
        assert media.status_code == 200 and len(media.content) == AUDIO.stat().st_size
        assert anon.get(f"/api/share/{share['token']}/media").status_code == 200
        assert anon.get("/api/dashboard").status_code == 401

        # -- role enforcement ------------------------------------------------
        client.post("/api/users", headers=headers,
                    json={"username": "patient1", "password": "pw-12345678", "role": "patient"})
        p = client.post("/api/auth/login", json={"username": "patient1", "password": "pw-12345678"})
        ph = {"Authorization": f"Bearer {p.json()['token']}"}
        assert client.get("/api/audit", headers=ph).status_code == 403

        # -- persistence across a restart ------------------------------------
        svc.stop()
        again = ComemService(svc.cfg.config_path, start_background=False)
        try:
            detail = again.event_detail(audio["event_id"])
            assert detail and detail["utterances"]
            assert again.reminders.get(tid)["status"] == "completed"
        finally:
            again.stop()
    finally:
        svc.stop()

