"""COMEM end-to-end demo against a live server, using the real models.

Run the server first (``python -m comem serve``), then:

    python scripts/demo_e2e.py

It captures the real test conversation (voice-system/tests/audio/convo_ami_nik.wav)
and a real camera sample photo, waits for the voice/face/memory workers, links
the discovered people, asks the memory questions, creates a reminder from a
family message, and exercises expiring share links. Everything is printed and
also written to ``reports/demo_e2e_output.txt``.

The admin password is read from data/admin_credentials.txt and never printed.
"""
from __future__ import annotations

import io
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx

BASE = os.environ.get("COMEM_URL", "http://127.0.0.1:8770")
ROOT = Path(__file__).resolve().parents[1]
PROJECT = ROOT.parent
AUDIO = PROJECT / "voice-system" / "tests" / "audio" / "convo_ami_nik.wav"
PHOTO = PROJECT / "face_identifier" / "captures" / "capture_20261212_224003_620878.jpg"
REPORT = ROOT / "reports" / "demo_e2e_output.txt"
IST = timezone(timedelta(hours=5, minutes=30))

OUT: list[str] = []


def log(msg: str = "") -> None:
    print(msg, flush=True)
    OUT.append(msg)


def step(title: str) -> None:
    log()
    log("=" * 78)
    log(title)
    log("=" * 78)


def read_admin_password() -> str:
    text = (ROOT / "data" / "admin_credentials.txt").read_text(encoding="utf-8")
    for line in text.splitlines():
        if line.lower().startswith("password:"):
            return line.split(":", 1)[1].strip()
    raise SystemExit("no password in admin_credentials.txt")


def now_local(minutes: int = 0) -> str:
    return (datetime.now(IST) + timedelta(minutes=minutes)).isoformat(timespec="seconds")


def wait_jobs(client: httpx.Client, headers: dict, timeout: float = 600) -> list[dict]:
    start = time.time()
    while time.time() - start < timeout:
        jobs = client.get("/api/jobs", headers=headers).json()["jobs"]
        active = [j for j in jobs if j["status"] in ("queued", "running", "retry")]
        if not active:
            return jobs
        time.sleep(4)
    raise SystemExit("jobs did not finish in time")


def main() -> int:
    if not AUDIO.exists():
        raise SystemExit(f"missing audio {AUDIO}")
    if not PHOTO.exists():
        raise SystemExit(f"missing photo {PHOTO}")

    client = httpx.Client(base_url=BASE, timeout=120)
    step("0. Health")
    health = client.get("/api/health").json()
    log(f"health: {health}")

    step("1. Login as primary caregiver")
    login = client.post("/api/auth/login",
                        json={"username": "admin", "password": read_admin_password()})
    login.raise_for_status()
    token = login.json()["token"]
    headers = {"Authorization": f"Bearer {token}"}
    me = client.get("/api/auth/me", headers=headers).json()
    log(f"logged in: {me.get('username')} role={me.get('role')} permissions={len(me.get('permissions', []))}")
    device_key = client.get("/api/models", headers=headers).json().get("device_key")

    step("2. Phone-style capture: real conversation audio (device key, no login)")
    t_audio = time.time()
    with open(AUDIO, "rb") as fh:
        r = client.post("/api/capture",
                        files={"file": (AUDIO.name, fh, "audio/wav")},
                        data={"modality": "audio", "captured_at": now_local(-30),
                              "device_id": "demo-phone"},
                        headers={"X-Device-Key": device_key})
    r.raise_for_status()
    env = r.json()
    audio_source, audio_event = env["source_id"], env.get("event_id")
    log(f"audio stored source={audio_source} event={audio_event} duplicate_of={env.get('duplicate_of')}")

    step("3. Capture photo of the visit (same event window)")
    with open(PHOTO, "rb") as fh:
        r = client.post("/api/capture",
                        files={"file": (PHOTO.name, fh, "image/jpeg")},
                        data={"modality": "photo", "captured_at": now_local(-29),
                              "device_id": "demo-phone"},
                        headers={"X-Device-Key": device_key})
    r.raise_for_status()
    env = r.json()
    photo_source, photo_event = env["source_id"], env.get("event_id")
    log(f"photo stored source={photo_source} event={photo_event}")

    step("4. Waiting for real voice/face/memory processing")
    jobs = wait_jobs(client, headers)
    for j in jobs:
        log(f"job {j['job_type']:<18} {j['status']:<10} attempts={j.get('attempts')} "
            f"error={(j.get('error') or '')[:160]}")

    step("5. Event after processing")
    ev = client.get(f"/api/events/{audio_event}", headers=headers).json()
    log(f"title: {ev.get('title')}")
    log(f"summary: {ev.get('summary')}")
    log(f"people: {[(p.get('name'), p.get('status')) for p in ev.get('people', [])]}")
    for u in ev.get("utterances", []):
        log(f"  [{float(u['start_s']):6.2f}-{float(u['end_s']):6.2f}] {u['display_label']}: {u['text']}")

    step("6. People discovered, linking voice+face to canonical persons")
    people = client.get("/api/people", headers=headers).json()
    for p in people:
        log(f"person {p['person_id']} name={p['name']!r} rel={p['relation']!r} status={p['status']}")
        for link in p.get("links", []):
            log(f"   link {link['module']}:{link['external_id']} status={link['status']}")
    # Merge duplicate "ami" candidates created by voice and face.
    ami = next((p for p in people if p["name"].lower() == "ami"
                and any(l["module"] == "voice" for l in p.get("links", []))), None)
    dupes = [p for p in people if p["name"].lower() == "ami" and p is not ami]
    if ami and dupes:
        for d in dupes:
            r = client.post(f"/api/people/{ami['person_id']}/merge/{d['person_id']}", headers=headers)
            log(f"merged {d['person_id']} into {ami['person_id']}: {r.status_code}")
    people = client.get("/api/people", headers=headers).json()
    for p in people:
        for link in p.get("links", []):
            if link["status"] == "candidate":
                r = client.post(f"/api/links/{link['link_id']}/confirm", headers=headers)
                log(f"confirmed {link['module']}:{link['external_id']} -> {p['name']}: {r.status_code}")
    if ami and not ami["relation"]:
        r = client.post(f"/api/people/{ami['person_id']}/rename",
                        json={"name": ami["name"], "relation": "self"}, headers=headers)
        log(f"named ami relation: {r.json().get('display_label')}")

    step("7. Memory questions (rule-based assistant, memory_core citations)")
    for q in ("Who visited me today?", "What did we talk about?", "When did Ami and Nik last talk?",
              "Who won the Nobel prize in 2019?"):
        t = time.time()
        r = client.post("/api/ask", json={"question": q}, headers=headers)
        body = r.json()
        log(f"Q: {q}")
        log(f"A: {body.get('spoken_answer')}")
        log(f"   abstained={body.get('abstained')} citations={body.get('citations')} "
            f"({time.time()-t:.2f}s)")

    step("8. Reminder created from a family message")
    msg_text = "Please remind me to take my blood pressure tablet tomorrow at 9 in the morning"
    r = client.post("/api/family/messages", json={"text": msg_text}, headers=headers)
    log(f"message posted: {r.status_code} {r.json()}")
    tasks = client.get("/api/tasks", headers=headers).json()
    for t in tasks:
        log(f"task {t['task_id']} {t['title']!r} due={t.get('due_at_local')} status={t['status']} "
            f"priority={t.get('priority')}")
    open_tasks = [t for t in tasks if t["status"] == "pending"]
    if open_tasks:
        task = open_tasks[0]
        tid = task["task_id"]
        snooze = client.post("/api/tasks/" + tid + "/snooze", json={"minutes": 10}, headers=headers)
        log(f"snooze {tid} by 10 min: {snooze.status_code} {str(snooze.json())[:160]}")
        ack = client.post("/api/tasks/" + tid + "/ack", json={"kind": "acknowledged"}, headers=headers)
        log(f"ack {tid}: {ack.status_code} {str(ack.json())[:160]}")
    else:
        log("NO TASK CREATED FROM FAMILY MESSAGE")

    step("9. Direct task creation (caregiver)")
    tomorrow = (datetime.now(IST) + timedelta(days=1)).replace(hour=10, minute=0, second=0)
    r = client.post("/api/tasks", json={"title": "Call Meera", "due_local": tomorrow.isoformat(),
                                        "notes": "from demo"}, headers=headers)
    log(f"created: {r.status_code} {r.json()}")

    step("10. Expiring share link (redeemed without login)")
    r = client.post("/api/share", json={"target_type": "source", "target_id": audio_source,
                                        "minutes": 30}, headers=headers)
    share = r.json()
    log(f"share: expires in {share.get('expires_in_minutes')} min, "
        f"token prefix {str(share.get('token'))[:8]}...")
    red = client.get(f"/api/share/{share['token']}")
    log(f"redeem: {red.status_code} {str(red.json())[:200]}")
    media = client.get(f"/api/share/{share['token']}/media")
    log(f"shared media: {media.status_code} bytes={len(media.content)}")

    step("11. Patient-mode note")
    r = client.post("/api/note", json={"question": "I watered the plants in the balcony"}, headers=headers)
    log(f"note: {r.status_code} {str(r.json())[:300]}")

    step("12. Dashboard snapshot")
    dash = client.get("/api/dashboard", headers=headers).json()
    log(f"dashboard keys: {list(dash)}")
    log(f"today events: {len(dash.get('today_events', []))}, "
        f"unknown people: {dash.get('unknown_people')}, "
        f"open tasks: {len(dash.get('open_tasks', []))}, "
        f"family messages today: {dash.get('family_messages_today')}")

    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text("\n".join(OUT), encoding="utf-8")
    log(f"\nreport written to {REPORT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
