"""Per-person folders under <data>/people/person_<id>.

Folders hold profile, faces, voice, photos, conversations, events and memories.
Media is never copied: the folders contain JSON manifests with paths that point
at the original files, so a photo exists exactly once on disk.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .config import Config
from .db import Store
from .ids import iso, utc_now

SUBFOLDERS = ("profile", "faces", "voice", "photos", "conversations", "events", "memories")


def root_dir(cfg: Config) -> Path:
    return Path(cfg.data_dir) / "people"


def person_dir(cfg: Config, person_id: str) -> Path:
    safe = "".join(ch for ch in person_id if ch.isalnum() or ch in "-_")
    return root_dir(cfg) / f"person_{safe}"


def ensure_person(cfg: Config, store: Store, person_id: str) -> dict[str, Any]:
    person = store.one("SELECT * FROM people WHERE person_id=?", (person_id,))
    if not person:
        raise ValueError(f"unknown person {person_id}")
    folder = person_dir(cfg, person_id)
    for sub in SUBFOLDERS:
        (folder / sub).mkdir(parents=True, exist_ok=True)

    links = [dict(r) for r in store.query(
        "SELECT module, external_id, external_label, confidence, status, confirmed_at"
        " FROM identity_links WHERE person_id=? ORDER BY module", (person_id,))]
    sightings = [dict(r) for r in store.query(
        "SELECT s.sighting_id, s.source_id, s.status, s.confidence, s.created_at, c.media_path"
        " FROM face_sightings s LEFT JOIN captures c ON c.source_id=s.source_id"
        " WHERE s.person_id=? ORDER BY s.created_at DESC LIMIT 500", (person_id,))]
    utterances = [dict(r) for r in store.query(
        "SELECT u.utterance_id, u.event_id, u.text, u.start_s, u.end_s, u.created_at,"
        " c.source_id, c.media_path FROM utterances u"
        " LEFT JOIN event_sources es ON es.event_id=u.event_id"
        " LEFT JOIN captures c ON c.source_id=es.source_id"
        " WHERE u.person_id=? ORDER BY u.created_at DESC LIMIT 500", (person_id,))]
    events = [dict(r) for r in store.query(
        "SELECT e.event_id, e.occurred_at, e.title, e.summary FROM event_people ep"
        " JOIN events e ON e.event_id=ep.event_id WHERE ep.person_id=?"
        " ORDER BY e.occurred_at DESC LIMIT 500", (person_id,))]
    conversations = [dict(r) for r in store.query(
        "SELECT DISTINCT cs.session_id, cs.title, cs.created_at, cs.updated_at,"
        " (SELECT COUNT(*) FROM chat_messages m2 WHERE m2.session_id=cs.session_id) AS messages"
        " FROM chat_sessions cs JOIN chat_messages m ON m.session_id=cs.session_id"
        " WHERE m.citations_json LIKE ? OR m.text LIKE ?"
        " ORDER BY cs.updated_at DESC LIMIT 200",
        (f"%{person_id}%", f"%{person['name']}%"))] if person["name"] else []
    aliases = [r["alias"] for r in store.query(
        "SELECT alias FROM person_aliases WHERE person_id=? ORDER BY alias", (person_id,))]
    memories = {
        "person_id": person_id,
        "name": person["name"],
        "notes": person["notes"],
        "aliases": aliases,
        "event_summaries": [{"event_id": e["event_id"], "occurred_at": e["occurred_at"],
                             "title": e["title"], "summary": e["summary"]} for e in events],
    }

    manifest = {
        "person": {
            "person_id": person["person_id"],
            "name": person["name"],
            "relation": person["relation"],
            "status": person["status"],
            "created_at": person["created_at"],
            "updated_at": iso(utc_now()),
        },
        "folder": str(folder),
        "folders": list(SUBFOLDERS),
        "counts": {
            "identity_links": len(links),
            "faces": len(sightings),
            "voice_utterances": len(utterances),
            "events": len(events),
            "conversations": len(conversations),
        },
        "media_policy": "references only; original files stay in the media folder",
    }
    (folder / "person.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    (folder / "profile" / "identity.json").write_text(
        json.dumps({"person": manifest["person"], "identity_links": links}, indent=2, ensure_ascii=False),
        encoding="utf-8")
    (folder / "faces" / "sightings.json").write_text(
        json.dumps([{**s, "media_path": s.get("media_path")} for s in sightings], indent=2,
                   ensure_ascii=False), encoding="utf-8")
    (folder / "voice" / "utterances.json").write_text(
        json.dumps([{**u, "media_path": u.get("media_path")} for u in utterances], indent=2,
                   ensure_ascii=False), encoding="utf-8")
    (folder / "photos" / "references.json").write_text(
        json.dumps([{"source_id": s["source_id"], "media_path": s.get("media_path"),
                     "seen_at": s["created_at"], "status": s["status"]} for s in sightings],
                   indent=2, ensure_ascii=False), encoding="utf-8")
    (folder / "events" / "events.json").write_text(
        json.dumps(events, indent=2, ensure_ascii=False), encoding="utf-8")
    (folder / "conversations" / "sessions.json").write_text(
        json.dumps(conversations, indent=2, ensure_ascii=False), encoding="utf-8")
    (folder / "memories" / "notes.json").write_text(
        json.dumps(memories, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    (folder / "profile" / "person.json").write_text(
        json.dumps({"person": manifest["person"], "aliases": aliases}, indent=2, ensure_ascii=False),
        encoding="utf-8")
    return manifest


def sync_all(cfg: Config, store: Store) -> dict[str, Any]:
    people = [r["person_id"] for r in store.query("SELECT person_id FROM people")]
    written = []
    errors = []
    for person_id in people:
        try:
            ensure_person(cfg, store, person_id)
            written.append(person_id)
        except Exception as exc:  # keep syncing the rest
            errors.append({"person_id": person_id, "error": str(exc)})
    return {"people": len(written), "written": written, "errors": errors,
            "root": str(root_dir(cfg))}
