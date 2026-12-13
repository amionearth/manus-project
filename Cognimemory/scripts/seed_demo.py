"""Seed a fictional demo household (Lakshmi Menon) into the local database.

Everything created here is fictional and clearly labelled as demo data in the
UI. Real accounts and memories are not modified. Re-running the script is
idempotent: demo records use fixed ids and are replaced, not duplicated.

Usage: python scripts/seed_demo.py [--reset]
"""
from __future__ import annotations

import hashlib
import shutil
import sys
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from comem.config import Config  # noqa: E402
from comem.db import Store  # noqa: E402
from comem.family import FamilyService  # noqa: E402
from comem.ids import iso, new_id  # noqa: E402

TZ = ZoneInfo("Asia/Kolkata")
DEMO_PASSWORD = "Demo1234!"

PEOPLE = {
    "demo_lakshmi": ("Lakshmi Menon", "self"),
    "demo_anu": ("Anu Menon", "daughter"),
    "demo_rahul": ("Rahul Menon", "son"),
    "demo_meera": ("Meera", "caregiver"),
    "demo_saraswati": ("Saraswati", "neighbour"),
    "demo_nair": ("Dr. Nair", "family doctor"),
}

USERS = [
    ("lakshmi", "Lakshmi Menon", "patient", "demo_lakshmi"),
    ("anu", "Anu Menon", "family", "demo_anu"),
    ("rahul", "Rahul Menon", "family", "demo_rahul"),
    ("meera", "Meera (caregiver)", "family", "demo_meera"),
]

# (key, days_ago, hour, title, summary, people, utterances[(speaker_key, text)])
EVENTS = [
    ("ev_visit_anu", 2, 16, "Anu's visit", "Anu visited Lakshmi and brought a bag of mangoes. They talked about the family function on Saturday and Anu said she would come again next week.",
     ["demo_anu"], [("demo_anu", "Amma, I brought you some mangoes from the market."),
                    ("demo_lakshmi", "That is very kind of you, koche. Sit down, I will make tea."),
                    ("demo_anu", "The family function is on Saturday. Rahul will pick you up at ten."),
                    ("demo_anu", "I will come again next week and bring the photos from the function.")]),
    ("ev_call_rahul", 4, 19, "Phone call with Rahul", "Rahul called in the evening. He asked about Lakshmi's health and said he would confirm the travel details for the function.",
     ["demo_rahul"], [("demo_rahul", "Amma, are you taking your tablet every morning?"),
                      ("demo_lakshmi", "Yes, Meera reminds me."),
                      ("demo_rahul", "Good. I will confirm the train timing and call you tomorrow.")]),
    ("ev_glasses", 1, 8, "Where the glasses were kept", "Lakshmi left her reading glasses on the bedside table next to the lamp before breakfast.",
     [], [("demo_lakshmi", "I have put my glasses on the bedside table.")]),
    ("ev_market", 3, 10, "Morning at the market", "Lakshmi went to the vegetable market with Meera and met Saraswati there. Saraswati invited her for tea on Sunday.",
     ["demo_meera", "demo_saraswati"], [("demo_saraswati", "Lakshmi, come for tea on Sunday, the children are visiting."),
                                        ("demo_lakshmi", "I will come after the morning pooja.")]),
    ("ev_appointment", 6, 11, "Appointment with Dr. Nair", "Dr. Nair checked Lakshmi's blood pressure, said it was normal, and asked her to continue the same tablet at nine in the morning.",
     ["demo_nair", "demo_meera"], [("demo_nair", "Your pressure is normal. Continue the tablet at nine every morning."),
                                   ("demo_meera", "I will write it in her reminder list, doctor.")]),
    ("ev_meera_garden", 0, 9, "Garden and the new fence", "Meera helped Lakshmi in the garden and they talked about the new fence the neighbour is building.",
     ["demo_meera"], [("demo_meera", "The fence will be finished by Friday."),
                      ("demo_lakshmi", "The jasmine will look nice next to it.")]),
    ("ev_handbag", 5, 15, "Handbag kept in the cupboard", "Lakshmi kept her handbag with the pension papers inside the steel almirah in the bedroom.",
     [], [("demo_lakshmi", "I have kept my handbag in the almirah with the papers.")]),
    ("ev_function_plan", 8, 18, "Planning the family function", "Anu and Rahul discussed the menu and the guest list for the family function with Lakshmi on a video call.",
     ["demo_anu", "demo_rahul"], [("demo_rahul", "We will order sadya from the caterer."),
                                  ("demo_anu", "Amma, do you want to invite Saraswati also?"),
                                  ("demo_lakshmi", "Yes, invite her and her daughter.")]),
]

TASKS = [
    ("Take the blood pressure tablet", 1, 9, 0, "pending", 1, "Take your blood pressure tablet at nine in the morning."),
    ("Drink water", 0, 15, 0, "pending", 1, "Remember to drink a glass of water."),
    ("Family function at Anu's house", 3, 10, 0, "pending", 2, "Rahul will pick you up at ten for the family function."),
    ("Tea at Saraswati's house", 2, 16, 0, "pending", 1, "Saraswati invited you for tea on Sunday afternoon."),
    ("Call Anu back", 1, 19, 30, "pending", 1, "Anu asked you to call her after the doctor visit."),
]

MESSAGES = [
    ("demo_anu", "family", "Amma, I reached home safely. The mangoes are in the kitchen.", 5),
    ("demo_lakshmi", "patient", "Thank you koche. They were very sweet.", 4),
    ("demo_rahul", "family", "I will pick you up at ten on Saturday for the function.", 3),
    ("demo_meera", "caregiver", "I have added the tablet reminder for nine in the morning.", 2),
    ("demo_anu", "family", "Call me when you finish your tea at Saraswati's.", 1),
]

PHOTOS = [
    ("photo_anu", "ev_visit_anu", "Mangoes on the kitchen table", "mangoes.jpg"),
    ("photo_function", "ev_function_plan", "Family function invitation", "function_invite.jpg"),
    ("photo_market", "ev_market", "Vegetables from the market", "market_vegetables.jpg"),
    ("photo_garden", "ev_meera_garden", "The garden and the new fence", "garden_fence.jpg"),
    ("photo_appointment", "ev_appointment", "Clinic appointment card", "clinic_card.jpg"),
]


DEMO_PHOTO_DIR = ROOT / "assets" / "demo_photos"


def _demo_photo(source: Path, path: Path) -> bool:
    """Copy a real demo photo. Missing assets are skipped, never faked."""
    if not source.is_file():
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, path)
    return True


def main(reset: bool = False) -> None:
    cfg = Config.load()
    store = Store(cfg.db_path)
    family = FamilyService(cfg, store)
    now = datetime.now(TZ)

    ids = {"demo_" + k: k for k in PEOPLE}
    with store.transaction() as conn:
        if reset:
            demo_event_ids = [e[0] for e in EVENTS]
            for eid in demo_event_ids:
                for table in ("event_sources", "event_people", "utterances"):
                    conn.execute(f"DELETE FROM {table} WHERE event_id=?", (eid,))
                conn.execute("DELETE FROM events WHERE event_id=?", (eid,))
            conn.execute("DELETE FROM events_fts WHERE event_id LIKE 'ev_%'")
            conn.execute("DELETE FROM captures WHERE source_id LIKE 'demo_photo_%'")
            conn.execute("DELETE FROM tasks WHERE task_id LIKE 'demo_task_%'")
            conn.execute("DELETE FROM messages WHERE message_id LIKE 'demo_msg_%'")
            conn.execute("DELETE FROM people WHERE person_id LIKE 'demo_%'")
            conn.execute("DELETE FROM family_users WHERE username IN ('lakshmi','anu','rahul','meera')")

        for pid, (name, relation) in PEOPLE.items():
            conn.execute(
                "INSERT OR REPLACE INTO people(person_id, name, relation, status, consent, consent_source, "
                "notes, created_at, updated_at) VALUES (?,?,?,'confirmed','given','demo seed',?,?,?)",
                (pid, name, relation, "Fictional demo person.", iso(now), iso(now)))

        for username, display, role, person_id in USERS:
            row = conn.execute("SELECT user_id FROM family_users WHERE username=?", (username,)).fetchone()
            if not row:
                family.create_user(username, DEMO_PASSWORD, role, display_name=display, person_id=person_id)

        # one placeholder capture so transcript-only events satisfy the FK
        conn.execute(
            "INSERT OR REPLACE INTO captures(source_id, capture_id, device_id, modality, captured_at, "
            "received_at, timezone, media_path, sha256, consent_context, metadata_json, duplicate_of, created_at) "
            "VALUES ('demo_seed', ?, 'demo-seed', 'note', ?, ?, 'Asia/Kolkata', NULL, NULL, 'demo seed', "
            "'{\"demo\": true}', NULL, ?)", (new_id("cap"), iso(now), iso(now), iso(now)))

        for key, days_ago, hour, title, summary, people, utterances in EVENTS:
            when = (now - timedelta(days=days_ago)).replace(hour=hour, minute=0, second=0, microsecond=0)
            conn.execute(
                "INSERT OR REPLACE INTO events(event_id, occurred_at, title, summary, status, memory_event_id, "
                "created_at, updated_at) VALUES (?,?,?,?,'active',NULL,?,?)",
                (key, iso(when), title, summary, iso(now), iso(now)))
            conn.execute("INSERT INTO events_fts(event_id, title, summary) VALUES (?,?,?)",
                         (key, title, summary))
            for pkey in people:
                conn.execute(
                    "INSERT OR REPLACE INTO event_people(event_id, person_id, status, confidence, source_id) "
                    "VALUES (?,?,'identified',0.95,NULL)", (key, pkey))
            for i, (speaker, text) in enumerate(utterances):
                conn.execute(
                    "INSERT INTO utterances(utterance_id, event_id, source_id, person_id, display_label, "
                    "speaker_status, text, start_s, end_s, confidence) VALUES (?,?,?,?,?,'identified',?,?,?,0.92)",
                    (new_id("utt"), key, "demo_seed", speaker, PEOPLE[speaker][0], text,
                     float(i * 5), float(i * 5 + 4)))

        media_root = cfg.media_root
        # stale records: a demo photo whose file disappeared is removed, not shown broken
        for row in store.query("SELECT source_id, media_path FROM captures WHERE source_id LIKE 'demo_photo_%'"):
            if row["media_path"] and not (media_root / row["media_path"]).is_file():
                conn.execute("DELETE FROM event_sources WHERE source_id=?", (row["source_id"],))
                conn.execute("DELETE FROM captures WHERE source_id=?", (row["source_id"],))
        for source_key, event_id, caption, filename in PHOTOS:
            source_id = f"demo_photo_{source_key}"
            rel = f"demo/{source_key}.jpg"
            path = media_root / rel
            if not _demo_photo(DEMO_PHOTO_DIR / filename, path):
                conn.execute("DELETE FROM event_sources WHERE source_id=?", (source_id,))
                conn.execute("DELETE FROM captures WHERE source_id=?", (source_id,))
                print(f"demo photo skipped (missing asset): {filename}")
                continue
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            captured = store.one("SELECT occurred_at FROM events WHERE event_id=?", (event_id,))
            conn.execute(
                "INSERT OR REPLACE INTO captures(source_id, capture_id, device_id, modality, captured_at, "
                "received_at, timezone, media_path, sha256, consent_context, metadata_json, duplicate_of, created_at) "
                "VALUES (?,?,'demo-seed','photo',?,?,'Asia/Kolkata',?,?,'demo seed',?,NULL,?)",
                (source_id, new_id("cap"), captured["occurred_at"], iso(now), rel, digest,
                 '{"demo": true, "caption": "' + caption + '"}', iso(now)))
            conn.execute("INSERT OR REPLACE INTO event_sources(event_id, source_id, role) VALUES (?,?,'evidence')",
                         (event_id, source_id))

        for title, days_ahead, hour, minute, status, priority, source_text in TASKS:
            due = (now + timedelta(days=days_ahead)).replace(hour=hour, minute=minute, second=0, microsecond=0)
            tid = "demo_task_" + hashlib.sha1(title.encode()).hexdigest()[:10]
            conn.execute(
                "INSERT OR REPLACE INTO tasks(task_id, title, action, due_at_utc, due_at_local, timezone, "
                "priority, status, created_by, created_by_user, source_text, confidence, medical, notes, "
                "created_at, updated_at) VALUES (?,?,?,?,?,'Asia/Kolkata',?,?,'family','demo',?,0.9,0,'DEMO',?,?)",
                (tid, title, "remind", iso(due.astimezone(ZoneInfo("UTC"))), iso(due), priority, status,
                 source_text, iso(now), iso(now)))

        session = store.one("SELECT session_id FROM family_sessions LIMIT 1")
        if not session:
            sid = new_id("fam")
            conn.execute("INSERT INTO family_sessions(session_id, title, created_at) VALUES (?,?,?)",
                         (sid, "Family", iso(now)))
        else:
            sid = session["session_id"]
        for user_key, role, text, days_ago in MESSAGES:
            mid = "demo_msg_" + hashlib.sha1((user_key + text).encode()).hexdigest()[:10]
            conn.execute(
                "INSERT OR REPLACE INTO messages(message_id, session_id, sender_user_id, role, text, source_id, "
                "created_at) VALUES (?,?,?,?,?,NULL,?)",
                (mid, sid, user_key, role, text,
                 iso((now - timedelta(days=days_ago)).replace(hour=10, minute=15, second=0, microsecond=0))))

    counts = {
        "people": store.one("SELECT COUNT(*) n FROM people WHERE person_id LIKE 'demo_%'")["n"],
        "events": store.one("SELECT COUNT(*) n FROM events WHERE event_id LIKE 'ev_%'")["n"],
        "utterances": store.one("SELECT COUNT(*) n FROM utterances")["n"],
        "photos": store.one("SELECT COUNT(*) n FROM captures WHERE source_id LIKE 'demo_photo_%'")["n"],
        "tasks": store.one("SELECT COUNT(*) n FROM tasks WHERE notes='DEMO'")["n"],
        "messages": store.one("SELECT COUNT(*) n FROM messages WHERE message_id LIKE 'demo_msg_%'")["n"],
        "users": store.one("SELECT COUNT(*) n FROM family_users WHERE username IN "
                           "('lakshmi','anu','rahul','meera')")["n"],
    }
    print("demo household seeded:", counts)
    print("demo logins: lakshmi, anu, rahul, meera — password:", DEMO_PASSWORD)
    store.close()


if __name__ == "__main__":
    main(reset="--reset" in sys.argv)
