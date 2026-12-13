"""Voice Review: inspect diarization output and correct speaker labels.

Corrections are written to the COMEM database (utterances + speaker_corrections)
and, when the voice module knows the cluster under the old label, renamed there too,
so future recordings use the corrected name. Nothing is invented: if a correction
cannot reach the module, the response says so.
"""
from __future__ import annotations

from typing import Any

from .db import Store
from .ids import iso, new_id, utc_now


def _speaker_rows(store: Store, source_id: str) -> list[dict[str, Any]]:
    rows = store.query(
        "SELECT speaker_key, display_label, speaker_status, person_id, confidence,"
        " COUNT(*) AS utterances, MIN(start_s) AS first_s, MAX(end_s) AS last_s"
        " FROM utterances WHERE source_id=? GROUP BY speaker_key, display_label, speaker_status, person_id, confidence"
        " ORDER BY first_s",
        (source_id,))
    corrections = {r["speaker_key"]: r for r in store.query(
        "SELECT * FROM speaker_corrections WHERE source_id=? ORDER BY created_at DESC", (source_id,))}
    speakers: dict[str, dict[str, Any]] = {}
    for row in rows:
        key = row["speaker_key"] or ""
        entry = speakers.setdefault(key, {
            "speaker_key": key,
            "display_label": row["display_label"],
            "status": row["speaker_status"],
            "person_id": row["person_id"],
            "confidence": row["confidence"],
            "utterances": 0,
            "first_s": row["first_s"],
            "last_s": row["last_s"],
            "corrected": False,
        })
        entry["utterances"] += row["utterances"]
        entry["first_s"] = min(x for x in [entry["first_s"], row["first_s"]] if x is not None) \
            if entry["first_s"] is not None or row["first_s"] is not None else None
        entry["last_s"] = max(x for x in [entry["last_s"], row["last_s"]] if x is not None) \
            if entry["last_s"] is not None or row["last_s"] is not None else None
        if key in corrections:
            entry["corrected"] = True
            entry["display_label"] = corrections[key]["name"]
            entry["person_id"] = corrections[key]["person_id"]
    return list(speakers.values())


def review(store: Store, limit: int = 8) -> list[dict[str, Any]]:
    sources = store.query(
        "SELECT c.source_id, c.captured_at, c.media_path,"
        " (SELECT COUNT(*) FROM utterances u WHERE u.source_id=c.source_id) AS utterance_count,"
        " (SELECT COUNT(DISTINCT u.speaker_key) FROM utterances u WHERE u.source_id=c.source_id) AS speaker_count,"
        " (SELECT COUNT(DISTINCT u.speaker_key) FROM utterances u WHERE u.source_id=c.source_id"
        "   AND u.speaker_status NOT IN ('identified')) AS unidentified_count"
        " FROM captures c WHERE c.modality='audio' AND EXISTS"
        " (SELECT 1 FROM utterances u WHERE u.source_id=c.source_id)"
        " ORDER BY c.captured_at DESC LIMIT ?",
        (limit,))
    result = []
    for source in sources:
        utterances = [dict(r) for r in store.query(
            "SELECT utterance_id, speaker_key, person_id, display_label, speaker_status, text,"
            " start_s, end_s, confidence FROM utterances WHERE source_id=? ORDER BY start_s",
            (source["source_id"],))]
        result.append({**dict(source), "speakers_detail": _speaker_rows(store, source["source_id"]),
                       "utterances": utterances})
    return result


def correct(store: Store, voice: Any, *, source_id: str, speaker_key: str,
            person_id: str | None = None, name: str | None = None,
            relation: str = "", actor: str | None = None) -> dict[str, Any]:
    utterances = store.query(
        "SELECT utterance_id, display_label, person_id FROM utterances WHERE source_id=? AND speaker_key=?",
        (source_id, speaker_key))
    if not utterances:
        raise ValueError("no utterances found for that speaker in this recording")
    old_label = utterances[0]["display_label"] or speaker_key
    resolved_name = (name or "").strip()
    resolved_person = person_id
    if resolved_person:
        person = store.one("SELECT person_id, name FROM people WHERE person_id=?", (resolved_person,))
        if not person:
            raise ValueError("unknown person")
        resolved_name = resolved_name or person["name"]
    if not resolved_name:
        raise ValueError("a name or person is required")

    store.execute("UPDATE utterances SET display_label=? WHERE source_id=? AND speaker_key=?",
                  (resolved_name, source_id, speaker_key))
    if resolved_person:
        store.execute("UPDATE utterances SET person_id=?, speaker_status='identified'"
                      " WHERE source_id=? AND speaker_key=?",
                      (resolved_person, source_id, speaker_key))
    correction_id = new_id("correction")
    store.execute(
        "INSERT INTO speaker_corrections(correction_id, source_id, speaker_key, person_id, name,"
        " old_label, corrected_by, created_at) VALUES (?,?,?,?,?,?,?,?)",
        (correction_id, source_id, speaker_key, resolved_person, resolved_name, old_label,
         actor, iso(utc_now())))

    module_result = {"renamed": False, "detail": "voice module not available"}
    if voice is not None and getattr(voice, "available", lambda: False)():
        try:
            known = {p.get("name"): p.get("person_id") for p in voice.list_people()}
            module_person = known.get(old_label)
            if module_person:
                voice.rename(module_person, resolved_name, relation or None)
                module_result = {"renamed": True, "detail": f"voice cluster {old_label} renamed to {resolved_name}"}
            else:
                module_result = {"renamed": False,
                                 "detail": f"no voice cluster named {old_label}; future recordings are unaffected"}
        except Exception as exc:  # honest, non-fatal
            module_result = {"renamed": False, "detail": f"{type(exc).__name__}: {exc}"}

    store.audit("voice.label_corrected", object_type="source", object_id=source_id,
                detail={"speaker_key": speaker_key, "name": resolved_name,
                        "person_id": resolved_person, "module": module_result["renamed"]})
    return {"ok": True, "correction_id": correction_id, "name": resolved_name,
            "person_id": resolved_person, "voice_module": module_result}
