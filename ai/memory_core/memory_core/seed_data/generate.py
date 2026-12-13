from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from memory_core import MemoryCore  # noqa: E402
from memory_core.core import iso_now  # noqa: E402

ANCHOR = datetime(2026, 12, 12, 12, 0, tzinfo=timezone.utc)


def stamp(days_ago: int, hour: int = 10, minute: int = 0) -> str:
    return (ANCHOR - timedelta(days=days_ago)).replace(hour=hour, minute=minute, second=0, microsecond=0).isoformat()


def text_record(idx: int, days_ago: int, text: str, person_id: str | None, label: str, source: str = "user", *, hour: int = 10, category: str = "routine", tags: list[str] | None = None) -> dict[str, Any]:
    when = stamp(days_ago, hour)
    return {"kind": "text", "payload": {"source_id": f"seed-{idx:02d}", "source": source, "person_id": person_id, "display_label": label, "text": text, "time": when}, "category": category, "tags": tags or []}


def voice_record(idx: int, days_ago: int, utterances: list[dict[str, Any]], *, hour: int = 10, category: str = "routine", tags: list[str] | None = None) -> dict[str, Any]:
    when = stamp(days_ago, hour)
    out = []
    cursor = 0.0
    for u in utterances:
        duration = max(1.2, len(u["text"].split()) / 2.5)
        out.append({"person_id": u.get("person_id"), "display_label": u["display_label"], "text": u["text"], "start": cursor, "end": cursor + duration,
                    "label_confidence": u.get("confidence", 0.99), "status": u.get("status", "identified")})
        cursor += duration + 0.15
    return {"kind": "voice", "payload": {"source_id": f"seed-{idx:02d}", "audio_path": f"seed://audio/{idx:02d}.wav", "captured_at": when, "utterances": out}, "category": category, "tags": tags or []}


def photo_record(idx: int, days_ago: int, caption: str, objects: list[str], *, hour: int = 8, category: str = "health") -> dict[str, Any]:
    when = stamp(days_ago, hour)
    return {"kind": "photo", "payload": {"source_id": f"seed-{idx:02d}", "image_path": f"seed://photos/{idx:02d}.jpg", "captured_at": when, "caption": caption, "objects": objects, "ocr_text": ""}, "category": category, "tags": objects}


def make_records() -> list[dict[str, Any]]:
    records = [
        text_record(1, 59, "Ami asked Nik, could you wash my car this weekend?", "ami", "Ami", category="car", tags=["Nik", "car", "wash", "request"]),
        voice_record(2, 58, [{"person_id": "nik", "display_label": "Nik", "text": "I washed Ami's car and added a pine freshener."}], category="car", tags=["car", "wash", "freshener"]),
        voice_record(3, 4, [{"person_id": "ami", "display_label": "Ami", "text": "I met Nik at the cafe."}, {"person_id": "nik", "display_label": "Nik", "text": "The car is washed, and I added a pine freshener."}], category="car", tags=["meet", "car", "freshener"]),
        text_record(4, 48, "Ami visited Dr. Rao for a checkup. Dr. Rao said to keep the appointment card for next month.", "ami", "Ami", category="doctor", tags=["doctor", "visit"]),
        text_record(5, 45, "Ami said the house keys were on the kitchen table.", "ami", "Ami", category="keys", tags=["keys", "kitchen"]),
        photo_record(6, 40, "Camera observation: Ami is taking a tablet with water at breakfast.", ["tablet", "water"], category="medicine"),
        text_record(7, 37, "Ami said the house keys had been moved to the hall drawer.", "ami", "Ami", category="keys", tags=["keys", "drawer"]),
        text_record(8, 34, "Ami said, I forgot my tablet yesterday.", "ami", "Ami", category="medicine", tags=["medicine", "missed"]),
        voice_record(9, 31, [{"person_id": "ami", "display_label": "Ami", "text": "Where did I leave my keys?"}, {"person_id": "ami", "display_label": "Ami", "text": "Where did I leave my keys?"}, {"person_id": "ami", "display_label": "Ami", "text": "Where did I leave my keys?"}], category="repeated_question", tags=["keys", "repeat", "ask"]),
        text_record(10, 28, "Mira sent a family message: I can visit Saturday and bring soup.", "mira", "Mira", source="family", category="family", tags=["visit", "soup"]),
        voice_record(11, 26, [{"person_id": "nikhil", "display_label": "Nikhil", "text": "I am Nikhil, not Nik. I will bring the blue book tomorrow."}], category="similar_names", tags=["book", "Nikhil"]),
        voice_record(12, 24, [{"person_id": None, "display_label": "Unknown speaker", "status": "unknown", "confidence": 0.0, "text": "I found a blue umbrella by the front gate."}], category="unknown_identity", tags=["umbrella"]),
        text_record(13, 20, "Ami said the house keys were put in her coat pocket.", "ami", "Ami", category="keys", tags=["keys", "coat"]),
        text_record(14, 18, "Ami and Nik talked about the garden flowers after lunch.", "ami", "Ami", category="people", tags=["Nik", "garden"]),
        text_record(15, 16, "Ami said she met Nikhil at the library, not Nik.", "ami", "Ami", category="similar_names", tags=["Nikhil", "library"]),
        photo_record(16, 14, "Camera observation: Ami is taking a tablet with water at breakfast.", ["tablet", "water"], category="medicine"),
        text_record(17, 12, "Ami said she called her sister Mira and they planned lunch.", "ami", "Ami", category="family", tags=["Mira", "lunch"]),
        text_record(18, 10, "Ami said the red scarf is in the bedroom basket.", "ami", "Ami", category="home", tags=["scarf", "bedroom"]),
        text_record(19, 9, "Ami asked, did I call cousin Ravi? The family calendar has no call entry.", "ami", "Ami", category="no_answer", tags=["Ravi", "call"]),
        text_record(20, 8, "Ami had tea with Mira and they discussed a visit to the park.", "ami", "Ami", category="family", tags=["Mira", "park"]),
        voice_record(21, 7, [{"person_id": "nik", "display_label": "Nik", "text": "I will bring the car paperwork when I visit next week."}], category="commitment", tags=["car", "paperwork"]),
        text_record(22, 1, "Ami said the appointment card is beside the telephone.", "ami", "Ami", hour=15, category="doctor", tags=["appointment", "telephone"]),
        voice_record(23, 5, [{"person_id": "ami", "display_label": "Ami", "text": "We met at the community garden."}, {"person_id": "nik", "display_label": "Nik", "text": "The car is running well."}], category="people", tags=["Nik", "car", "meet"]),
        text_record(24, 3, "Ami said she watered the plants by the back door.", "ami", "Ami", category="home", tags=["plants", "door"]),
        text_record(25, 2, "Ami said she could not remember whether she took the tablet this morning.", "ami", "Ami", category="medicine", tags=["tablet", "uncertain"]),
        text_record(26, 1, "Ami said the house keys are in her coat pocket now.", "ami", "Ami", category="keys", tags=["keys", "coat"]),
    ]
    routine = [
        (58, "Ami read the newspaper with breakfast.", "home"), (56, "Ami listened to a piano recording in the living room.", "music"),
        (54, "Ami and Mira spoke about the weather.", "family"), (52, "Ami watered the plants in the kitchen.", "home"),
        (50, "Ami wrote a shopping list for apples and bread.", "shopping"), (46, "Ami had lunch at home with Mira.", "family"),
        (44, "Ami put the blue book beside the lamp.", "home"), (42, "Ami saw Nik at the market.", "people"),
        (39, "Ami listened to the radio after dinner.", "music"), (36, "Ami walked through the garden with Mira.", "family"),
        (33, "Ami sorted postcards at the dining table.", "home"), (30, "Ami bought oranges at the corner shop.", "shopping"),
        (27, "Ami put the appointment card in a small envelope.", "doctor"), (25, "Ami and Nik discussed a new car wash nearby.", "car"),
    ]
    for offset, text, cat in routine:
        idx = len(records) + 1
        records.append(text_record(idx, offset, text, "ami", "Ami", category=cat, tags=[]))
    if len(records) != 40:
        raise AssertionError(f"generator produced {len(records)} records, expected 40")
    return records


def write_contract_inputs(output_dir: Path) -> list[dict[str, Any]]:
    output_dir.mkdir(parents=True, exist_ok=True)
    records = make_records()
    manifest = []
    for record in records:
        kind, payload = record["kind"], record["payload"]
        path = output_dir / f"{payload['source_id']}.{kind}.json"
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        manifest.append({"source_id": payload["source_id"], "kind": kind, "category": record["category"], "tags": record["tags"], "file": path.name})
    (output_dir / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return records


def build_database(config_path: Path, output_dir: Path) -> tuple[MemoryCore, dict[str, str]]:
    records = write_contract_inputs(output_dir)
    core = MemoryCore(config_path, database_path=output_dir / "demo.sqlite3")
    # Dataset construction is deterministic and must not depend on a currently running LLM server.
    core.config.setdefault("runtime", {})["enable_extraction"] = False
    core.runner.enabled = False
    for record in records:
        getattr(core, f"ingest_{record['kind']}")(record["payload"])
    result = core.run_background(60)
    if result["remaining"] or result["errors"]:
        raise RuntimeError(f"seed ingestion incomplete: {result}")
    source_to_event = {r["source_id"]: r["event_id"] for r in core.conn.execute("SELECT source_id,event_id FROM event_sources")}
    _add_curated_fixture_facts(core, records, source_to_event)
    _add_fixture_links(core, source_to_event)
    core.rebuild_indexes()
    return core, source_to_event


def _ensure_object(core: MemoryCore, entity_id: str, name: str) -> None:
    core.conn.execute("INSERT OR IGNORE INTO entities(entity_id,entity_type,canonical_name,confidence,identity_status,created_at) VALUES(?,?,?,?,?,?)", (entity_id, "object", name, 1.0, "identified", iso_now()))
    core.conn.execute("INSERT OR IGNORE INTO aliases(entity_id,alias_norm,alias_text,confidence) VALUES(?,?,?,1.0)", (entity_id, name.casefold(), name))


def _add_curated_fixture_facts(core: MemoryCore, records: list[dict[str, Any]], source_to_event: dict[str, str]) -> None:
    _ensure_object(core, "obj_house_keys", "house keys")
    _ensure_object(core, "obj_ami_car", "Ami's car")
    _ensure_object(core, "obj_tablet", "tablet")
    for record in records:
        source_id = record["payload"]["source_id"]
        event_id = source_to_event[source_id]
        tagset = {t.casefold() for t in record.get("tags", [])}
        text = " ".join(u["text"] for u in record["payload"].get("utterances", [])) if record["kind"] == "voice" else record["payload"].get("text", record["payload"].get("caption", ""))
        for tag in record.get("tags", []):
            role = "action" if tag.casefold() in {"wash", "meet", "repeat", "visit"} else "object"
            core._keyword(event_id, tag, role)
        if "ami" in text.casefold() or record["payload"].get("person_id") == "ami":
            core._keyword(event_id, "Ami", "person", "ami")
        if "nik" in text.casefold():
            core._keyword(event_id, "Nik", "person", "nik")
        participants = {"seed-01": ["nik"], "seed-02": ["ami"], "seed-03": ["ami", "nik"], "seed-14": ["nik"], "seed-15": ["nikhil"], "seed-17": ["mira"], "seed-23": ["ami", "nik"]}.get(source_id, [])
        for person_id in participants:
            core.conn.execute("INSERT OR IGNORE INTO event_people(event_id,person_id,status,confidence) VALUES(?,?,?,1.0)", (event_id, person_id, "identified"))
        if source_id == "seed-01":
            core.add_assertion(event_id=event_id, source_id=source_id, action="asked Nik to wash", object_text="Ami's car", kind="said", confidence=0.99, subject_entity_id="ami", subject_text="Ami", claim_text="Ami asked Nik to wash her car.")
        elif source_id == "seed-02":
            core.add_assertion(event_id=event_id, source_id=source_id, action="washed", object_text="Ami's car; added a pine freshener", kind="said", confidence=0.99, subject_entity_id="nik", subject_text="Nik", claim_text="Nik said he washed Ami's car and added a pine freshener.")
        elif source_id == "seed-03":
            voice = core.conn.execute("SELECT utterance_id FROM utterances WHERE source_id=? AND person_id='nik' LIMIT 1", (source_id,)).fetchone()
            core.add_assertion(event_id=event_id, source_id=source_id, action="reported car work", object_text="washed Ami's car and added a pine freshener", kind="said", confidence=0.99, subject_entity_id="nik", subject_text="Nik", source_utterance_id=voice[0] if voice else None, claim_text="Nik said the car was washed and he added a pine freshener.")
        if source_id in {"seed-05", "seed-07", "seed-13", "seed-26"}:
            loc = {"seed-05": "kitchen table", "seed-07": "hall drawer", "seed-13": "coat pocket", "seed-26": "coat pocket"}[source_id]
            core.add_state(entity_id="obj_house_keys", attribute="location", value=loc, valid_from=record["payload"].get("time", record["payload"].get("captured_at")), source_event=event_id, source_id=source_id, kind="said", confidence=0.95)
        if source_id in {"seed-06", "seed-16"}:
            core.add_assertion(event_id=event_id, source_id=source_id, action="took tablet", object_text="with water at breakfast", kind="observed", confidence=0.75, subject_entity_id="ami", subject_text="Ami", claim_text="A camera observation showed Ami taking a tablet with water at breakfast.")
            core.add_state(entity_id="obj_tablet", attribute="dose_status", value="taken by Ami", valid_from=record["payload"]["captured_at"], source_event=event_id, source_id=source_id, kind="observed", confidence=0.75)
        if source_id == "seed-08":
            core.add_assertion(event_id=event_id, source_id=source_id, action="reported missed", object_text="tablet", kind="said", confidence=0.95, subject_entity_id="ami", subject_text="Ami", claim_text="Ami said she forgot her tablet.")
    core.conn.commit()


def _add_fixture_links(core: MemoryCore, source_to_event: dict[str, str]) -> None:
    import uuid
    related = [("seed-01", "seed-02", "follow_up"), ("seed-02", "seed-03", "repeats"), ("seed-05", "seed-07", "state_change"), ("seed-07", "seed-13", "state_change"), ("seed-13", "seed-26", "state_change")]
    for a, b, rel in related:
        core.conn.execute("INSERT OR IGNORE INTO links(link_id,from_event,to_event,relation,confidence,created_by,created_at) VALUES(?,?,?,?,?,?,?)",
                          ("lnk_" + uuid.uuid4().hex[:12], source_to_event[a], source_to_event[b], rel, 0.96, "seed_fixture", iso_now()))
    core.conn.commit()


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate 40 contract-valid synthetic inputs and build a demo SQLite database.")
    parser.add_argument("--config", type=Path, default=ROOT / "config.yaml")
    parser.add_argument("--output", type=Path, default=ROOT / "seed_data" / "generated")
    parser.add_argument("--inputs-only", action="store_true")
    args = parser.parse_args()
    records = write_contract_inputs(args.output)
    if args.inputs_only:
        print(f"Wrote {len(records)} contract-valid inputs to {args.output}")
        return
    core = MemoryCore(args.config, database_path=args.output / "demo.sqlite3")
    core.config.setdefault("runtime", {})["enable_extraction"] = False
    core.runner.enabled = False
    for record in records:
        getattr(core, f"ingest_{record['kind']}")(record["payload"])
    result = core.run_background(60)
    source_to_event = {r["source_id"]: r["event_id"] for r in core.conn.execute("SELECT source_id,event_id FROM event_sources")}
    _add_curated_fixture_facts(core, records, source_to_event)
    _add_fixture_links(core, source_to_event)
    core.rebuild_indexes()
    print(json.dumps({"inputs": len(records), "events": core.conn.execute("SELECT count(*) FROM events").fetchone()[0], "jobs": result, "database": str(core.db_path)}, indent=2))
    core.close()


if __name__ == "__main__":
    main()
