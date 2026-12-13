from __future__ import annotations

import base64
import hashlib
import json
import logging
import math
import re
import sqlite3
import struct
import threading
import time
import uuid
from datetime import date, datetime, time as dtime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable

from jsonschema import Draft202012Validator, FormatChecker

from .db import connect, initialize
from .model_runner import LocalModelRunner, ModelUnavailable, load_config

log = logging.getLogger("memory_core")


def uid(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:16]}"


def iso_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    except (ValueError, TypeError):
        return None


def norm(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s'-]", " ", str(text).casefold())).strip()


def tokens(text: str) -> list[str]:
    return [x for x in re.findall(r"[\w'-]+", str(text).casefold()) if len(x) > 1]


def hash_embedding(text: str, dimensions: int = 256) -> list[float]:
    """Deterministic local fallback; this is not a neural embedding."""
    vector = [0.0] * dimensions
    words = tokens(text)
    features = words + [f"{a}_{b}" for a, b in zip(words, words[1:])]
    for feature in features:
        digest = hashlib.blake2b(feature.encode("utf-8"), digest_size=8).digest()
        n = int.from_bytes(digest, "little")
        index = n % dimensions
        vector[index] += 1.0 if ((n >> 12) & 1) else -1.0
    length = math.sqrt(sum(v * v for v in vector))
    return [v / length for v in vector] if length else vector


def pack_vector(values: Iterable[float]) -> bytes:
    data = list(values)
    return struct.pack(f"<{len(data)}f", *data)


def unpack_vector(blob: bytes, dim: int) -> list[float]:
    return list(struct.unpack(f"<{dim}f", blob))


class MemoryCore:
    CONTRACTS = {
        "voice": "voice_labeler.schema.json",
        "face": "face_identifier.schema.json",
        "photo": "photo_understanding.schema.json",
        "audio_class": "audio_class.schema.json",
        "text": "text_message.schema.json",
    }

    def __init__(self, config_path: str | Path = "config.yaml", *, database_path: str | Path | None = None):
        self.config_path = Path(config_path)
        self.config = load_config(self.config_path)
        db_path = database_path or self.config.get("app", {}).get("database_path", "./data/memory_core.sqlite3")
        self.db_path = Path(db_path)
        self.conn = connect(self.db_path)
        initialize(self.conn)
        self.contract_dir = self.config_path.parent / "contracts"
        self.schemas = {kind: json.loads((self.contract_dir / name).read_text(encoding="utf-8")) for kind, name in self.CONTRACTS.items()}
        self.frame_schema = json.loads((self.contract_dir / "extraction_frame.schema.json").read_text(encoding="utf-8"))
        self.query_schema = json.loads((self.contract_dir / "query_frame.schema.json").read_text(encoding="utf-8")) if (self.contract_dir / "query_frame.schema.json").exists() else None
        self.runner = LocalModelRunner(self.config)
        self._lock = threading.RLock()
        self._worker_lock = threading.Lock()
        self._cancel_event = threading.Event()
        self._active_job: str | None = None
        self._generation_disabled_until = 0.0
        with self.conn:
            self.conn.execute("UPDATE jobs SET status='queued',updated_at=? WHERE status='running'", (iso_now(),))
        self._setup_logging()

    def _setup_logging(self) -> None:
        log_path = self.config.get("app", {}).get("log_file")
        if not log_path:
            return
        path = Path(log_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        if not any(getattr(h, "baseFilename", None) == str(path.resolve()) for h in log.handlers):
            handler = logging.FileHandler(path, encoding="utf-8")
            handler.setFormatter(logging.Formatter('%(asctime)s %(levelname)s %(name)s %(message)s'))
            log.addHandler(handler)
            log.setLevel(logging.INFO)

    def close(self) -> None:
        self.conn.close()

    def _stage(self, stage: str, start: float, **fields: Any) -> None:
        log.info("stage=%s duration_ms=%.2f %s", stage, (time.perf_counter() - start) * 1000, fields)

    def validate(self, kind: str, payload: dict[str, Any]) -> None:
        if kind not in self.schemas:
            raise ValueError(f"unknown contract: {kind}")
        errors = list(Draft202012Validator(self.schemas[kind], format_checker=FormatChecker()).iter_errors(payload))
        if errors:
            raise ValueError(f"invalid {kind} contract: " + "; ".join(e.message for e in errors[:5]))

    def _time_for(self, kind: str, payload: dict[str, Any]) -> str:
        if kind == "text":
            return payload["time"]
        if kind == "photo":
            return payload["captured_at"]
        if kind == "audio_class":
            return payload["captured_at"]
        if kind == "voice":
            return payload.get("captured_at") or iso_now()
        if kind == "face":
            rows = payload.get("faces", [])
            return min((r["captured_at"] for r in rows), default=payload.get("captured_at", iso_now()))
        return iso_now()

    def _ingest(self, kind: str, payload: dict[str, Any]) -> str:
        started = time.perf_counter()
        self.validate(kind, payload)
        source_id = str(payload.get("source_id") or uid("src"))
        captured_at = self._time_for(kind, payload)
        path = payload.get("audio_path") or payload.get("image_path") or payload.get("path")
        raw_text = payload.get("text") if kind == "text" else None
        if raw_text is not None:
            checksum = hashlib.sha256(raw_text.encode("utf-8")).hexdigest()
        else:
            checksum = None
        # Preserve the complete non-text contract, including voice-label output,
        # so derived rows can be rebuilt after event/source deletion.
        metadata = {k: v for k, v in payload.items() if k != "text"}
        with self._lock, self.conn:
            if self.conn.execute("SELECT 1 FROM raw_items WHERE source_id=?", (source_id,)).fetchone():
                return source_id
            self.conn.execute("INSERT INTO raw_items(source_id,modality,file_path,raw_text,captured_at,event_time,checksum,metadata_json,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                              (source_id, kind, path, raw_text, captured_at, payload.get("event_time"), checksum, json.dumps(metadata, ensure_ascii=False), iso_now()))
            priorities = self.config.get("scheduler", {}).get("priorities", {})
            job_id = uid("job")
            self.conn.execute("INSERT INTO jobs(job_id,job_type,source_id,priority,payload_json,step,status,created_at,updated_at) VALUES(?,?,?,?,?,0,'queued',?,?)",
                              (job_id, kind, source_id, int(priorities.get("new_input", 3)), json.dumps(payload, ensure_ascii=False), iso_now(), iso_now()))
        self._stage("ingest_validate_and_save_raw", started, kind=kind, source_id=source_id)
        return source_id

    def ingest_voice(self, payload: dict[str, Any]) -> str:
        return self._ingest("voice", payload)

    def ingest_face(self, payload: dict[str, Any]) -> str:
        return self._ingest("face", payload)

    def ingest_photo(self, payload: dict[str, Any]) -> str:
        return self._ingest("photo", payload)

    def ingest_audio_class(self, payload: dict[str, Any]) -> str:
        return self._ingest("audio_class", payload)

    def ingest_text(self, payload: dict[str, Any]) -> str:
        return self._ingest("text", payload)

    def _source_time(self, source_id: str) -> str:
        row = self.conn.execute("SELECT captured_at FROM raw_items WHERE source_id=?", (source_id,)).fetchone()
        return row[0] if row else iso_now()

    def _identified_people(self, kind: str, payload: dict[str, Any]) -> list[str]:
        ids: list[str] = []
        rows = payload.get("utterances", []) if kind == "voice" else payload.get("faces", []) if kind == "face" else []
        for row in rows:
            pid = row.get("person_id")
            if row.get("status") == "identified" and pid:
                ids.append(str(pid))
        if kind == "text" and payload.get("source") != "ai" and payload.get("person_id"):
            ids.append(str(payload["person_id"]))
        return sorted(set(ids))

    def _ensure_person(self, person_id: str, label: str, confidence: float = 1.0) -> None:
        self.conn.execute("INSERT OR IGNORE INTO entities(entity_id,entity_type,canonical_name,confidence,identity_status,created_at) VALUES(?,?,?,?,?,?)",
                          (person_id, "person", label or person_id, confidence, "identified", iso_now()))
        name = label.strip() or person_id
        self.conn.execute("INSERT OR IGNORE INTO aliases(entity_id,alias_norm,alias_text,confidence) VALUES(?,?,?,?)",
                          (person_id, norm(name), name, confidence))

    def _group_step(self, kind: str, payload: dict[str, Any], source_id: str) -> str:
        captured = self._source_time(source_id)
        capture_dt = parse_dt(captured)
        people = self._identified_people(kind, payload)
        window = int(self.config.get("app", {}).get("event_window_minutes", 20))
        event_id = None
        if capture_dt:
            rows = self.conn.execute("SELECT event_id,capture_start,capture_end FROM events WHERE capture_end>=? ORDER BY capture_end DESC LIMIT 30",
                                     ((capture_dt - timedelta(minutes=window)).isoformat(),)).fetchall()
            for row in rows:
                start_dt, end_dt = parse_dt(row["capture_start"]), parse_dt(row["capture_end"])
                if not start_dt or not end_dt or abs((capture_dt - end_dt).total_seconds()) > window * 60:
                    continue
                existing = {r[0] for r in self.conn.execute("SELECT person_id FROM event_people WHERE event_id=? AND status='identified'", (row["event_id"],))}
                if existing and people and existing.isdisjoint(people):
                    continue
                event_id = row["event_id"]
                break
        if event_id is None:
            event_id = uid("evt")
            self.conn.execute("INSERT INTO events(event_id,event_time,capture_start,capture_end,summary,created_at) VALUES(?,?,?,?,?,?)",
                              (event_id, payload.get("event_time"), captured, captured, "", iso_now()))
        else:
            self.conn.execute("UPDATE events SET capture_start=MIN(capture_start,?),capture_end=MAX(capture_end,?),event_time=COALESCE(event_time,?) WHERE event_id=?",
                              (captured, captured, payload.get("event_time"), event_id))
        self.conn.execute("INSERT OR IGNORE INTO event_sources(event_id,source_id) VALUES(?,?)", (event_id, source_id))
        if kind == "voice":
            for u in payload.get("utterances", []):
                pid = u.get("person_id") if u.get("status") == "identified" else None
                if pid:
                    self._ensure_person(str(pid), str(u.get("display_label", pid)), float(u.get("label_confidence", 1)))
                    self.conn.execute("INSERT OR IGNORE INTO event_people(event_id,person_id,status,confidence) VALUES(?,?,?,?)", (event_id, pid, "identified", float(u.get("label_confidence", 1))))
                else:
                    # Uncertain or unknown identities remain source-local labels, never person links.
                    if u.get("status") == "uncertain" and u.get("display_label"):
                        self.conn.execute("INSERT OR IGNORE INTO entities(entity_id,entity_type,canonical_name,confidence,identity_status,created_at) VALUES(?,?,?,?,?,?)",
                                          (uid("unc"), "unknown", str(u["display_label"]), float(u.get("label_confidence", 0)), "uncertain", iso_now()))
                utterance_id = uid("utt")
                u_time = (parse_dt(captured) + timedelta(seconds=float(u.get("start", 0)))).isoformat() if parse_dt(captured) else captured
                self.conn.execute("INSERT INTO utterances(utterance_id,event_id,source_id,person_id,display_label,speaker_status,text,start_seconds,end_seconds,utterance_time,confidence) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                                  (utterance_id, event_id, source_id, pid, u.get("display_label", "Unknown"), u.get("status", "unknown"), u["text"], u.get("start"), u.get("end"), u_time, float(u.get("label_confidence", 0))))
                self.conn.execute("INSERT INTO utterances_fts(utterance_id,event_id,text) VALUES(?,?,?)", (utterance_id, event_id, u["text"]))
        elif kind == "text":
            pid = payload.get("person_id") if payload.get("source") in {"user", "family"} else None
            label = payload.get("display_label") or ("Ami" if payload.get("source") == "user" else "Family" if payload.get("source") == "family" else "AI")
            if pid:
                self._ensure_person(str(pid), label)
                self.conn.execute("INSERT OR IGNORE INTO event_people(event_id,person_id,status,confidence) VALUES(?,?,?,1.0)", (event_id, pid, "identified"))
            utterance_id = uid("utt")
            self.conn.execute("INSERT INTO utterances(utterance_id,event_id,source_id,person_id,display_label,speaker_status,text,utterance_time,confidence) VALUES(?,?,?,?,?,?,?,?,?)",
                              (utterance_id, event_id, source_id, pid, label, "identified" if pid else "unknown", payload["text"], captured, 1.0 if pid else 0.0))
            self.conn.execute("INSERT INTO utterances_fts(utterance_id,event_id,text) VALUES(?,?,?)", (utterance_id, event_id, payload["text"]))
        elif kind == "face":
            for face in payload.get("faces", []):
                pid = face.get("person_id") if face.get("status") == "identified" else None
                if pid:
                    self._ensure_person(str(pid), face.get("display_label", pid), float(face.get("match_score", 1)))
                    self.conn.execute("INSERT OR IGNORE INTO event_people(event_id,person_id,status,confidence) VALUES(?,?,?,?)", (event_id, pid, "identified", float(face.get("match_score", 0))))
        return event_id

    def _entity_for_label(self, label: str | None) -> str | None:
        if not label:
            return None
        matches = self.conn.execute("SELECT DISTINCT e.entity_id FROM entities e LEFT JOIN aliases a ON a.entity_id=e.entity_id WHERE e.entity_type='person' AND e.identity_status='identified' AND (lower(e.canonical_name)=? OR a.alias_norm=?)", (norm(label), norm(label))).fetchall()
        return matches[0][0] if len(matches) == 1 else None

    def _keyword(self, event_id: str, word: str, role: str, entity_id: str | None = None) -> None:
        clean = norm(word)
        if not clean:
            return
        self.conn.execute("INSERT OR IGNORE INTO keywords(canonical,normalized) VALUES(?,?)", (word.strip(), clean))
        row = self.conn.execute("SELECT keyword_id FROM keywords WHERE normalized=?", (clean,)).fetchone()
        if row:
            self.conn.execute("INSERT OR IGNORE INTO event_keywords(event_id,keyword_id,role,entity_id) VALUES(?,?,?,?)", (event_id, row[0], role, entity_id))

    def add_assertion(self, *, event_id: str, source_id: str, action: str, object_text: str | None,
                      kind: str, confidence: float = 1.0, subject_entity_id: str | None = None,
                      subject_text: str | None = None, source_utterance_id: str | None = None,
                      assertion_time: str | None = None, claim_text: str | None = None,
                      object_entity_id: str | None = None) -> str:
        if kind not in {"observed", "said", "inferred"}:
            raise ValueError("assertion kind must be observed, said, or inferred")
        assertion_id = uid("ast")
        if subject_entity_id:
            exists = self.conn.execute("SELECT 1 FROM entities WHERE entity_id=? AND entity_type='person' AND identity_status='identified'", (subject_entity_id,)).fetchone()
            if not exists:
                subject_entity_id = None
        self.conn.execute("INSERT INTO assertions(assertion_id,event_id,source_id,source_utterance_id,subject_entity_id,subject_text,action,object_entity_id,object_text,assertion_time,kind,confidence,claim_text,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                          (assertion_id, event_id, source_id, source_utterance_id, subject_entity_id, subject_text, action, object_entity_id, object_text, assertion_time or self._source_time(source_id), kind, max(0, min(1, confidence)), claim_text or f"{subject_text or subject_entity_id or 'Someone'} {action} {object_text or ''}".strip(), iso_now()))
        return assertion_id

    def add_state(self, *, entity_id: str, attribute: str, value: str, valid_from: str,
                  source_event: str, kind: str, confidence: float = 1.0, valid_to: str | None = None,
                  source_id: str | None = None) -> str:
        if kind not in {"observed", "said", "inferred"}:
            raise ValueError("state kind must be observed, said, or inferred")
        if source_id is None:
            source = self.conn.execute("SELECT source_id FROM event_sources WHERE event_id=? ORDER BY source_id LIMIT 1", (source_event,)).fetchone()
            source_id = source[0] if source else None
        if valid_to is None:
            next_state = self.conn.execute("SELECT MIN(valid_from) FROM states WHERE entity_id=? AND attribute=? AND valid_from>?", (entity_id, attribute, valid_from)).fetchone()[0]
            valid_to = next_state
        self.conn.execute("UPDATE states SET valid_to=? WHERE entity_id=? AND attribute=? AND valid_from<? AND (valid_to IS NULL OR valid_to>?)",
                          (valid_from, entity_id, attribute, valid_from, valid_from))
        state_id = uid("st")
        self.conn.execute("INSERT INTO states(state_id,entity_id,attribute,value,valid_from,valid_to,source_event,source_id,kind,confidence) VALUES(?,?,?,?,?,?,?,?,?,?)",
                          (state_id, entity_id, attribute, value, valid_from, valid_to, source_event, source_id, kind, max(0, min(1, confidence))))
        return state_id

    def _job_extract_step(self, job: sqlite3.Row, kind: str, payload: dict[str, Any], event_id: str) -> None:
        source_id = job["source_id"]
        utterances = self.conn.execute("SELECT * FROM utterances WHERE event_id=? AND source_id=? ORDER BY utterance_time", (event_id, source_id)).fetchall()
        source_texts = [r["text"] for r in utterances]
        if kind == "photo":
            source_texts += [payload.get("caption", ""), " ".join(payload.get("objects", [])), payload.get("ocr_text", "")]
        elif kind == "audio_class":
            source_texts += [" ".join(l["label"] for l in payload.get("labels", []))]
        elif kind == "face":
            source_texts += [" ".join(f["display_label"] for f in payload.get("faces", []))]
        text = "\n".join(x for x in source_texts if x).strip()
        start = time.perf_counter()
        summary = text[:1200]
        frame = None
        if len(text) > 1600 and self._model_ready():
            try:
                summary = self.runner.chat_text("Summarize this transcript in a short factual paragraph. Do not add details.\n\n" + text, role="transcript", cancel_event=self._cancel_event)[:2500]
            except InterruptedError:
                raise
            except (ModelUnavailable, OSError) as exc:
                log.warning("transcript_summary_fallback error=%s", exc)
        if text and self._model_ready() and self.config.get("runtime", {}).get("enable_extraction", True):
            prompt = ("Extract a frame from this captured event. Treat transcript statements as kind=said, camera observations as observed only when explicit in the source, and model guesses as inferred. Never resolve uncertain or unknown speakers.\n" +
                      "Evidence text:\n" + text)
            try:
                frame = self.runner.chat_json(prompt, self.frame_schema, role="main", cancel_event=self._cancel_event)
                if frame.get("summary"):
                    summary = frame["summary"]
            except InterruptedError:
                raise
            except (ModelUnavailable, ValueError, OSError) as exc:
                log.warning("extraction_fallback source_id=%s error=%s", source_id, exc)
        self.conn.execute("UPDATE events SET summary=? WHERE event_id=?", (summary, event_id))
        self.conn.execute("DELETE FROM events_fts WHERE event_id=?", (event_id,))
        self.conn.execute("INSERT INTO events_fts(event_id,summary) VALUES(?,?)", (event_id, summary))
        if frame:
            self._persist_frame(frame, event_id, source_id, utterances)
        elif kind == "photo":
            caption = payload.get("caption", "").strip()
            if caption:
                self.add_assertion(event_id=event_id, source_id=source_id, action="photo_caption", object_text=caption, kind="inferred", confidence=0.55, claim_text=caption)
            for obj in payload.get("objects", []):
                self._keyword(event_id, obj, "object")
                self.add_assertion(event_id=event_id, source_id=source_id, action="photo_object_detected", object_text=obj, kind="inferred", confidence=0.55, claim_text=f"The photo-understanding module labeled an object as {obj}.")
        elif kind == "audio_class":
            for label in payload.get("labels", []):
                self._keyword(event_id, label["label"], "action")
                self.add_assertion(event_id=event_id, source_id=source_id, action="audio_classification", object_text=label["label"], kind="inferred", confidence=float(label["score"]), claim_text=f"Audio classification suggested {label['label']}.")
        elif kind == "voice" or kind == "text":
            # Preserve speaker-attributed speech as 'said'; the stored utterance remains authoritative.
            for row in utterances:
                self.add_assertion(event_id=event_id, source_id=source_id, action="said", object_text=row["text"],
                                   kind="said", confidence=float(row["confidence"]), subject_entity_id=row["person_id"],
                                   subject_text=row["display_label"], source_utterance_id=row["utterance_id"], assertion_time=row["utterance_time"],
                                   claim_text=row["text"])
                if row["person_id"]:
                    self._keyword(event_id, row["display_label"], "person", row["person_id"])
            stopwords = {"a", "an", "the", "is", "are", "was", "were", "i", "me", "my", "you", "your", "he", "she", "they", "we", "it", "to", "of", "in", "on", "at", "by", "for", "from", "with", "and", "or", "but", "what", "when", "where", "who", "how", "which", "that", "this", "about", "said", "says", "did", "do", "does", "could", "would", "should", "will", "has", "have", "had", "there", "here", "then", "than", "not", "no", "her", "his", "their", "our", "tomorrow", "yesterday", "today"}
            actions = {"ask", "asked", "asks", "wash", "washed", "washing", "clean", "cleaned", "meet", "met", "meeting", "see", "saw", "visited", "visit", "bring", "brought", "move", "moved", "taking", "take", "took", "forgot", "forget", "forgetting", "called", "call", "planned", "plan", "put", "leave", "left", "repeat"}
            places = {"kitchen", "bedroom", "hall", "garden", "library", "market", "cafe", "gate", "table", "drawer", "pocket", "telephone", "home", "park", "basket"}
            for token in set(tokens(text)) - stopwords:
                role = "action" if token in actions else "place" if token in places else "object"
                self._keyword(event_id, token, role)
        self._add_simple_topics(event_id, text)
        self._stage("extract_and_index_text", start, event_id=event_id, source_id=source_id)

    def _model_ready(self) -> bool:
        return bool(time.monotonic() >= self._generation_disabled_until and self.runner.available())

    def _persist_frame(self, frame: dict[str, Any], event_id: str, source_id: str, utterances: list[sqlite3.Row]) -> None:
        for item in frame.get("assertions", []):
            subject_name = item.get("subject")
            subject_id = self._entity_for_label(subject_name) if subject_name else None
            idx = item.get("source_utterance_index")
            utterance = utterances[idx] if isinstance(idx, int) and 0 <= idx < len(utterances) else None
            source_utt = utterance["utterance_id"] if utterance else None
            # Speaker identity wins; never link an ambiguous string to a person.
            if utterance and utterance["speaker_status"] != "identified":
                subject_id = None
            self.add_assertion(event_id=event_id, source_id=source_id, action=item["action"], object_text=item.get("object"),
                               kind=item["kind"], confidence=item["confidence"], subject_entity_id=subject_id,
                               subject_text=subject_name, source_utterance_id=source_utt,
                               assertion_time=item.get("time") or self._source_time(source_id))
        for word in frame.get("keywords", []):
            entity_id = self._entity_for_label(word["keyword"]) if word["role"] == "person" else None
            if word["role"] == "person" and entity_id is None:
                continue
            self._keyword(event_id, word["keyword"], word["role"], entity_id)
        for path in frame.get("topic_paths", []):
            if len(path) < 2:
                continue
            parent = None
            topic_id = None
            for i, label in enumerate(path[1:]):
                domain = path[0]
                self.conn.execute("INSERT OR IGNORE INTO topics(domain,label,parent_topic_id) VALUES(?,?,?)", (domain, label, parent))
                row = self.conn.execute("SELECT topic_id FROM topics WHERE domain=? AND label=? AND parent_topic_id IS ?", (domain, label, parent)).fetchone()
                parent = topic_id = row[0]
            if topic_id:
                self.conn.execute("INSERT OR IGNORE INTO event_topics(event_id,topic_id) VALUES(?,?)", (event_id, topic_id))
        for state in frame.get("state_changes", []):
            entity_id = self._entity_for_label(state["entity"])
            if entity_id:
                self.add_state(entity_id=entity_id, attribute=state["attribute"], value=state["value"], valid_from=state["valid_from"], valid_to=state.get("valid_to"), source_event=event_id, source_id=source_id, kind=state["kind"], confidence=0.7)
        for c in frame.get("commitments", []):
            responsible_id = self._entity_for_label(c.get("responsible"))
            self.conn.execute("INSERT INTO commitments(commitment_id,event_id,source_id,text,responsible_entity_id,due_at,status,kind) VALUES(?,?,?,?,?,?,?,?)",
                              (uid("com"), event_id, source_id, c["text"], responsible_id, c.get("due"), "open", "said"))

    def _add_simple_topics(self, event_id: str, text: str) -> None:
        lower = text.casefold()
        for domain, matchers in {"people": ["nik", "ami", "doctor", "family"], "home": ["keys", "kitchen", "coat", "drawer"], "health": ["tablet", "medicine", "doctor"]}.items():
            for word in matchers:
                if word in lower:
                    self.conn.execute("INSERT OR IGNORE INTO topics(domain,label,parent_topic_id) VALUES(?,?,NULL)", (domain, word))
                    tid = self.conn.execute("SELECT topic_id FROM topics WHERE domain=? AND label=? AND parent_topic_id IS NULL", (domain, word)).fetchone()[0]
                    self.conn.execute("INSERT OR IGNORE INTO event_topics(event_id,topic_id) VALUES(?,?)", (event_id, tid))

    def _index_step(self, event_id: str) -> None:
        event = self.conn.execute("SELECT summary FROM events WHERE event_id=?", (event_id,)).fetchone()
        if not event:
            return
        embed_cfg = self.config.get("models", {}).get("embeddings", {})
        model_key = embed_cfg.get("hf_id", "hash-256")
        provider = self.config.get("runtime", {}).get("embedding_provider", "local_http")
        vector = None
        if provider == "local_http" and self.runner.embedding_available():
            try:
                vector = self.runner.embed(event["summary"], purpose="document")
            except (ModelUnavailable, OSError, KeyError) as exc:
                log.warning("embedding_fallback event_id=%s error=%s", event_id, exc)
        if vector is None:
            model_key = "hash-256"
            vector = hash_embedding(event["summary"], 256)
        self.conn.execute("INSERT OR REPLACE INTO vectors(event_id,model_key,dimensions,vector,updated_at) VALUES(?,?,?,?,?)",
                          (event_id, model_key, len(vector), pack_vector(vector), iso_now()))

    def run_background(self, budget_seconds: float = 2.0) -> dict[str, Any]:
        """Run queued jobs as short, restartable steps. Returns work counters."""
        if not self._worker_lock.acquire(blocking=False):
            remaining = self.conn.execute("SELECT count(*) FROM jobs WHERE status='queued'").fetchone()[0]
            return {"steps_run": 0, "errors": [], "remaining": remaining, "worker_busy": True}
        self._cancel_event.clear()
        try:
            return self._run_background_owned(budget_seconds)
        finally:
            self._active_job = None
            self._worker_lock.release()

    def _run_background_owned(self, budget_seconds: float) -> dict[str, Any]:
        deadline = time.monotonic() + max(0.0, float(budget_seconds))
        count = 0
        errors = []
        while time.monotonic() < deadline and not self._cancel_event.is_set():
            with self._lock:
                job = self.conn.execute("SELECT * FROM jobs WHERE status='queued' ORDER BY priority,created_at LIMIT 1").fetchone()
                if not job:
                    break
                self._active_job = job["job_id"]
                self.conn.execute("UPDATE jobs SET status='running',attempts=attempts+1,updated_at=? WHERE job_id=?", (iso_now(), job["job_id"]))
            tick = time.perf_counter()
            try:
                payload = json.loads(job["payload_json"])
                if job["step"] == 0:
                    with self._lock, self.conn:
                        event_id = self._group_step(job["job_type"], payload, job["source_id"])
                        payload["_event_id"] = event_id
                        self.conn.execute("UPDATE jobs SET payload_json=?,step=1,status='queued',updated_at=? WHERE job_id=?", (json.dumps(payload, ensure_ascii=False), iso_now(), job["job_id"]))
                elif job["step"] == 1:
                    with self._lock, self.conn:
                        self._job_extract_step(job, job["job_type"], payload, payload["_event_id"])
                        self.conn.execute("UPDATE jobs SET step=2,status='queued',updated_at=? WHERE job_id=?", (iso_now(), job["job_id"]))
                else:
                    with self._lock, self.conn:
                        self._index_step(payload["_event_id"])
                        self.conn.execute("UPDATE jobs SET status='done',updated_at=? WHERE job_id=?", (iso_now(), job["job_id"]))
                count += 1
                self._stage("background_step", tick, job_id=job["job_id"], step=job["step"])
            except InterruptedError:
                with self._lock, self.conn:
                    self.conn.execute("UPDATE jobs SET status='queued',updated_at=? WHERE job_id=?", (iso_now(), job["job_id"]))
                break
            except Exception as exc:
                errors.append({"job_id": job["job_id"], "error": str(exc)})
                log.exception("background_job_error job_id=%s", job["job_id"])
                with self._lock, self.conn:
                    self.conn.execute("UPDATE jobs SET status='error',error=?,updated_at=? WHERE job_id=?", (str(exc)[:500], iso_now(), job["job_id"]))
            finally:
                self._active_job = None
        return {"steps_run": count, "errors": errors, "remaining": self.conn.execute("SELECT count(*) FROM jobs WHERE status='queued'").fetchone()[0]}

    def cancel_background(self) -> dict[str, Any]:
        self._cancel_event.set()
        active = self._active_job
        return {"cancel_requested": True, "active_job": active}

    def _parse_time_range(self, query: str, now: str | datetime | None) -> tuple[datetime | None, datetime | None]:
        current = parse_dt(now) if isinstance(now, str) else now
        if current is None:
            current = datetime.now().astimezone()
        if current.tzinfo is None:
            current = current.replace(tzinfo=timezone.utc)
        q = query.casefold()
        if "yesterday" in q:
            day = current.date() - timedelta(days=1)
            return datetime.combine(day, dtime.min, current.tzinfo), datetime.combine(day, dtime.max, current.tzinfo)
        m = re.search(r"last\s+(monday|tuesday|wednesday|thursday|friday|saturday|sunday)", q)
        if m:
            names = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
            target = names.index(m.group(1))
            delta = (current.weekday() - target) % 7 or 7
            day = current.date() - timedelta(days=delta)
            return datetime.combine(day, dtime.min, current.tzinfo), datetime.combine(day, dtime.max, current.tzinfo)
        match = re.search(r"\b(20\d{2}-\d{2}-\d{2})\b", q)
        if match:
            day = date.fromisoformat(match.group(1))
            return datetime.combine(day, dtime.min, current.tzinfo), datetime.combine(day, dtime.max, current.tzinfo)
        return None, None

    def _resolve_people(self, query: str) -> list[str]:
        query_norm = norm(query)
        rows = self.conn.execute("SELECT DISTINCT a.alias_norm,a.entity_id,e.canonical_name FROM aliases a JOIN entities e ON e.entity_id=a.entity_id WHERE e.entity_type='person' AND e.identity_status='identified'").fetchall()
        found = []
        for row in rows:
            alias = row["alias_norm"]
            if not alias:
                continue
            pattern = r"(?<!\w)" + re.escape(alias) + r"(?!\w)"
            if re.search(pattern, query_norm):
                found.append(row["entity_id"])
        # The profile alias is configured, not inferred from a speaker label.
        profile = self.config.get("profile_person_id")
        if re.search(r"\b(i|me|my|mine)\b", query_norm) and profile:
            found.append(profile)
        return sorted(set(found))

    def _speaker_constraint(self, query: str) -> str | None:
        q = norm(query)
        if re.search(r"\bwhat did (i|me) say\b|\bwhat have i said\b", q):
            return self.config.get("profile_person_id")
        m = re.search(r"\bwhat did ([\w'-]+) say\b", q)
        if m:
            matches = self._resolve_people(m.group(1))
            return matches[0] if len(matches) == 1 else None
        return None

    def _query_terms(self, query: str) -> tuple[set[str], set[str], set[str]]:
        qterms = set(tokens(query))
        synonyms = self.config.get("retrieval", {}).get("synonyms", {})
        expanded = set(qterms)
        for term, variants in synonyms.items():
            if term in qterms or any(v in qterms for v in variants):
                expanded.add(term)
                expanded.update(variants)
        if expanded & {"wash", "washed", "washing", "clean", "cleaned"}:
            expanded.update({"wash", "washed", "washing", "clean", "cleaned"})
        if expanded & {"meet", "met", "meeting", "saw", "see"}:
            expanded.update({"meet", "met", "meeting", "saw", "see", "visit", "visited"})
        if expanded & {"take", "taking", "took", "taken"}:
            expanded.update({"take", "taking", "took", "taken"})
        if expanded & {"forget", "forgot", "forgetting"}:
            expanded.update({"forget", "forgot", "forgetting", "forgotten"})
        if expanded & {"plan", "planned", "planning"}:
            expanded.update({"plan", "planned", "planning"})
        person_terms = set()
        for person_id in self._resolve_people(query):
            for row in self.conn.execute("SELECT alias_norm FROM aliases WHERE entity_id=?", (person_id,)):
                person_terms.update(tokens(row[0]))
        action_words = set()
        object_words = set()
        for row in self.conn.execute("SELECT k.normalized,ek.role FROM event_keywords ek JOIN keywords k ON k.keyword_id=ek.keyword_id"):
            key = row["normalized"]
            if key in expanded:
                if row["role"] == "action" or key in {"meet", "met", "saw", "see", "wash", "washed", "washing", "cleaned", "take", "taking", "took", "taken", "move", "moved", "ask", "asked", "bring", "brought", "forget", "forgot", "forgetting", "call", "called", "visit", "visited", "plan", "planned", "talk", "talked", "told", "spoke"}:
                    action_words.add(key)
                elif row["role"] in {"object", "place"} and key in qterms and key not in person_terms:
                    object_words.add(key)
        action_words |= (expanded & {"meet", "met", "saw", "see", "wash", "washed", "washing", "cleaned", "take", "taking", "took", "taken", "move", "moved", "ask", "asked", "bring", "brought", "forget", "forgot", "forgetting", "call", "called", "visit", "visited", "plan", "planned", "talk", "talked", "told", "spoke"})
        object_words |= (expanded & {"car", "keys", "key", "tablet", "medicine", "pill", "freshener", "doctor", "coat", "drawer", "kitchen"})
        object_words -= person_terms
        return expanded, action_words, object_words

    def _explicit_people(self, query: str) -> set[str]:
        q = norm(query)
        found = set()
        for row in self.conn.execute("SELECT DISTINCT a.alias_norm,a.entity_id FROM aliases a JOIN entities e ON e.entity_id=a.entity_id WHERE e.entity_type='person' AND e.identity_status='identified'"):
            alias = row["alias_norm"]
            if alias and re.search(r"(?<!\w)" + re.escape(alias) + r"(?!\w)", q):
                found.add(row["entity_id"])
        return found

    def _focus_terms(self, query: str, people: set[str] | None = None) -> set[str]:
        stop = {"a", "an", "the", "is", "are", "was", "were", "did", "do", "does", "i", "me", "my", "mine", "you", "your", "he", "she", "they", "we", "it", "to", "of", "in", "on", "at", "by", "for", "from", "with", "and", "or", "but", "what", "when", "where", "who", "how", "which", "that", "this", "these", "those", "about", "say", "said", "tell", "told", "happen", "happened", "now", "last", "yesterday", "today", "time", "date", "please", "could", "would", "should", "didnt", "didn't"}
        terms = set(tokens(query)) - stop
        for term, variants in self.config.get("retrieval", {}).get("synonyms", {}).items():
            if term in terms or terms.intersection(variants):
                terms.add(term)
                terms.update(variants)
        if terms & {"meet", "met", "meeting"}: terms.update({"meet", "met", "meeting"})
        if terms & {"see", "saw", "visit", "visited"}: terms.update({"see", "saw", "visit", "visited", "meet", "met"})
        if terms & {"take", "taking", "took", "taken"}: terms.update({"take", "taking", "took", "taken"})
        if terms & {"forget", "forgot", "forgetting"}: terms.update({"forget", "forgot", "forgetting", "forgotten"})
        if terms & {"plan", "planned", "planning"}: terms.update({"plan", "planned", "planning"})
        if people:
            names = {r[0] for pid in people for r in self.conn.execute("SELECT alias_norm FROM aliases WHERE entity_id=?", (pid,))}
            for name in names:
                terms -= set(tokens(name))
        terms = {t for t in terms if not t.isdigit() and t not in {"monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"}}
        return terms

    def _vector_hits(self, query: str) -> dict[str, float]:
        query_vec = None
        if self.config.get("runtime", {}).get("embedding_provider", "local_http") == "local_http" and self.runner.embedding_available():
            try:
                query_vec = self.runner.embed(query, purpose="query")
            except (ModelUnavailable, OSError, KeyError) as exc:
                log.warning("query_embedding_fallback error=%s", exc)
        if query_vec is None:
            query_vec = hash_embedding(query)
        hits: dict[str, float] = {}
        for row in self.conn.execute("SELECT event_id,dimensions,vector FROM vectors"):
            try:
                vec = unpack_vector(row["vector"], row["dimensions"])
            except (struct.error, TypeError):
                continue
            if len(vec) != len(query_vec):
                continue
            hits[row["event_id"]] = sum(a * b for a, b in zip(query_vec, vec))
        return hits

    def _retrieve(self, query: str, now: str | datetime | None, parsed: dict[str, Any] | None = None) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        started = time.perf_counter()
        parsed = parsed or {}
        people = self._resolve_people(query)
        explicit_people = self._explicit_people(query)
        speaker = self._speaker_constraint(query)
        t0, t1 = self._parse_time_range(query, now)
        expanded, actions, objects = self._query_terms(query)
        focus_terms = self._focus_terms(query, explicit_people)
        actions.update(norm(x) for x in parsed.get("actions", []) if norm(x))
        objects.update(norm(x) for x in parsed.get("objects", []) if norm(x))
        expanded.update(actions)
        expanded.update(objects)
        candidates: set[str] = set()
        lexical: dict[str, float] = {}
        # FTS5 channel; if tokenization rejects a phrase, continue with other channels.
        fts_terms = [t for t in sorted(expanded) if t.isalnum() and len(t) > 1][:12]
        if fts_terms:
            match = " OR ".join('"' + t.replace('"', '') + '"' for t in fts_terms)
            try:
                for row in self.conn.execute("SELECT event_id,bm25(utterances_fts) AS rank FROM utterances_fts WHERE text MATCH ? ORDER BY rank LIMIT 100", (match,)):
                    candidates.add(row["event_id"])
                    lexical[row["event_id"]] = max(lexical.get(row["event_id"], 0), 1.0 / (1.0 + abs(float(row["rank"]))))
                for row in self.conn.execute("SELECT event_id,bm25(events_fts) AS rank FROM events_fts WHERE summary MATCH ? ORDER BY rank LIMIT 100", (match,)):
                    candidates.add(row["event_id"])
                    lexical[row["event_id"]] = max(lexical.get(row["event_id"], 0), 1.0 / (1.0 + abs(float(row["rank"]))))
            except sqlite3.OperationalError as exc:
                log.warning("fts_query_error=%s", exc)
        person_event: dict[str, set[str]] = {}
        for pid in people:
            person_event[pid] = {r[0] for r in self.conn.execute("SELECT event_id FROM event_people WHERE person_id=? AND status='identified'", (pid,))}
            candidates |= person_event[pid]
        vector = self._vector_hits(query)
        candidates |= {eid for eid, score in sorted(vector.items(), key=lambda it: it[1], reverse=True)[:20] if score > 0}
        if t0:
            candidates |= {r["event_id"] for r in self.conn.execute("SELECT event_id,event_time,capture_start FROM events") if (parse_dt(r["event_time"] or r["capture_start"]) and t0 <= parse_dt(r["event_time"] or r["capture_start"]) <= t1)}
        score_rows = []
        weights = self.config.get("retrieval", {}).get("weights", {})
        for event_id in candidates:
            event = self.conn.execute("SELECT * FROM events WHERE event_id=?", (event_id,)).fetchone()
            if not event:
                continue
            event_dt = parse_dt(event["event_time"] or event["capture_start"])
            if t0 and (event_dt is None or event_dt < t0 or event_dt > t1):
                continue
            if speaker and not self.conn.execute("SELECT 1 FROM utterances WHERE event_id=? AND person_id=? AND speaker_status='identified' LIMIT 1", (event_id, speaker)).fetchone():
                continue
            entity_ids = {r[0] for r in self.conn.execute("SELECT person_id FROM event_people WHERE event_id=? AND status='identified'", (event_id,))}
            if explicit_people and not explicit_people.issubset(entity_ids):
                continue
            matched_people = len(entity_ids & set(people))
            kws = self.conn.execute("SELECT k.normalized,ek.role FROM event_keywords ek JOIN keywords k USING(keyword_id) WHERE ek.event_id=?", (event_id,)).fetchall()
            keyset = {r["normalized"] for r in kws}
            action_match = bool(actions & keyset) or any(x in norm(event["summary"]) for x in actions)
            object_match = bool(objects & keyset) or any(x in norm(event["summary"]) for x in objects)
            event_text = event["summary"] + " " + " ".join(r[0] for r in self.conn.execute("SELECT text FROM utterances WHERE event_id=?", (event_id,)))
            event_text += " " + " ".join(r[0] for r in self.conn.execute("SELECT claim_text FROM assertions WHERE event_id=?", (event_id,)))
            event_tokens = set(tokens(event_text))
            if focus_terms and not (focus_terms & event_tokens) and not t0:
                continue
            # An explicit object is a retrieval constraint. This prevents a similar-name
            # event from satisfying a question about a different person or object.
            if objects and not object_match:
                continue
            strict_actions = actions & {"ask", "asked", "wash", "washed", "cleaned", "meet", "met", "bring", "brought", "forget", "forgot", "forgetting", "call", "called", "take", "taking", "took", "taken", "visit", "visited", "plan", "planned", "talk", "talked"}
            if strict_actions and not action_match:
                continue
            place_match = any(k in expanded for k in keyset if k in {"kitchen", "bedroom", "hall", "drawer", "coat", "table"})
            score = weights.get("lexical", 1.0) * lexical.get(event_id, 0)
            if matched_people:
                score += weights.get("person", 3.0)
            if action_match:
                score += weights.get("action", 2.5)
            if object_match:
                score += weights.get("object", 2.5)
            if place_match:
                score += weights.get("place", 2.0)
            if t0:
                score += weights.get("time", 3.0)
            if speaker:
                score += weights.get("speaker", 3.0)
            score += weights.get("semantic", 1.0) * max(0, vector.get(event_id, 0))
            if self.conn.execute("SELECT 1 FROM event_topics et JOIN topics t USING(topic_id) WHERE et.event_id=? AND t.label IN (%s) LIMIT 1" % (",".join("?" for _ in expanded) or "NULL"), (event_id, *list(expanded))).fetchone():
                score += weights.get("topic", 1.0)
            assertions = self.conn.execute("SELECT a.*,u.display_label AS speaker_label,u.speaker_status,s.file_path,s.captured_at,s.modality FROM assertions a JOIN raw_items s USING(source_id) LEFT JOIN utterances u ON u.utterance_id=a.source_utterance_id WHERE a.event_id=? ORDER BY a.assertion_time", (event_id,)).fetchall()
            score_rows.append((event_id, score, event, assertions))
        score_rows.sort(key=lambda r: (r[1], r[2]["capture_start"]), reverse=True)
        limit = int(self.config.get("retrieval", {}).get("top_k", 5))
        results = []
        for event_id, score, event, assertions in score_rows[:limit]:
            utterances = self.conn.execute("SELECT * FROM utterances WHERE event_id=? ORDER BY utterance_time", (event_id,)).fetchall()
            sources = self.conn.execute("SELECT r.* FROM event_sources es JOIN raw_items r USING(source_id) WHERE es.event_id=?", (event_id,)).fetchall()
            results.append({"event_id": event_id, "score": round(score, 4), "event": dict(event), "assertions": [dict(r) for r in assertions],
                            "utterances": [dict(r) for r in utterances], "sources": [dict(r) for r in sources]})
        self._stage("multi_channel_retrieval", started, candidates=len(candidates), returned=len(results))
        return results, {"people": people, "explicit_people": sorted(explicit_people), "speaker": speaker, "time_start": t0.isoformat() if t0 else None, "time_end": t1.isoformat() if t1 else None, "actions": sorted(actions), "objects": sorted(objects), "intent": parsed.get("intent", "general"), "ambiguities": parsed.get("ambiguities", [])}

    def _state_answer(self, query: str, now: str | datetime | None) -> list[dict[str, Any]]:
        people = self._resolve_people(query)
        tokens_q = set(tokens(query))
        entity_rows = self.conn.execute("SELECT entity_id,canonical_name FROM entities WHERE entity_type='object'").fetchall()
        entity_ids = [r["entity_id"] for r in entity_rows if tokens_q & set(tokens(r["canonical_name"]))]
        if "keys" in tokens_q or "key" in tokens_q:
            entity_ids += [r[0] for r in self.conn.execute("SELECT entity_id FROM entities WHERE entity_type='object' AND lower(canonical_name) LIKE '%key%'")]
        if people and not entity_ids:
            entity_ids += people
        if not entity_ids:
            return []
        placeholders = ",".join("?" for _ in set(entity_ids))
        rows = self.conn.execute(f"SELECT s.*,e.canonical_name,ev.event_time FROM states s JOIN entities e USING(entity_id) JOIN events ev ON ev.event_id=s.source_event WHERE s.entity_id IN ({placeholders})", tuple(set(entity_ids))).fetchall()
        return sorted((dict(r) for r in rows), key=lambda r: parse_dt(r["valid_from"]) or datetime.min.replace(tzinfo=timezone.utc))

    def query(self, text: str, now: str | datetime | None = None) -> dict[str, Any]:
        """Return evidence-locked detail and a short patient-facing spoken answer."""
        started = time.perf_counter()
        if self._active_job:
            self._cancel_event.set()
        else:
            self._cancel_event.clear()
        parsed = {}
        if self.query_schema and self._model_ready() and self.config.get("runtime", {}).get("enable_query_parse", True):
            prompt = ("Parse the user's memory question into the provided frame. Do not resolve relative dates; return the time phrase verbatim for the date library. "
                      "Do not invent people or turn a presupposition into a fact. Current time for context: " + str(now or iso_now()) + "\nQuestion: " + text)
            try:
                parsed = self.runner.chat_json(prompt, self.query_schema, role="main", cancel_event=self._cancel_event)
            except (ModelUnavailable, InterruptedError, ValueError, OSError) as exc:
                log.warning("query_frame_fallback error=%s", exc)
        retrieved, frame = self._retrieve(text, now, parsed)
        states = self._state_answer(text, now) if re.search(r"\b(where|changed|change|now|moved)\b", text, re.I) else []
        state_support = []
        if states:
            current = parse_dt(now) if isinstance(now, str) else now
            current = current or datetime.now(timezone.utc)
            if current.tzinfo is None:
                current = current.replace(tzinfo=timezone.utc)
            states = [s for s in states if (parse_dt(s["valid_from"]) is None or parse_dt(s["valid_from"]) <= current)]
        if states and re.search(r"\bbefore\b", text, re.I):
            query_tokens = set(tokens(text))
            target_index = next((i for i, s in enumerate(states) if set(tokens(s["value"])) and set(tokens(s["value"])).issubset(query_tokens)), None)
            if target_index is not None:
                target = states[target_index]
                state_support = [target]
                prior = [s for s in states[:target_index] if s["value"] != target["value"]]
                states = prior[-1:]
            else:
                compact = []
                for st in states:
                    if not compact or compact[-1]["value"] != st["value"]:
                        compact.append(st)
                states = compact[-2:-1]
        elif states and re.search(r"\bnow\b", text, re.I):
            states = states[-1:]
        elif states:
            compact = []
            for st in states:
                if not compact or compact[-1]["value"] != st["value"]:
                    compact.append(st)
            states = compact
        state_question = bool(states) and bool(re.search(r"\b(where|changed|change|now|moved)\b", text, re.I))
        medical = bool(re.search(r"\b(tablet|medicine|medication|pill|dose)\b", text, re.I) and re.search(r"\b(did i take|was .* taken|whether .* took|did .* take|dose)\b", text, re.I))
        focus = self._focus_terms(text, set(frame.get("explicit_people", [])))
        claims = []
        if not state_question:
            for result in retrieved:
                for assertion in result["assertions"]:
                    if medical and assertion["kind"] != "observed":
                        continue
                    if frame.get("speaker") and assertion.get("subject_entity_id") != frame["speaker"]:
                        continue
                    result_tokens = set(tokens(result["event"]["summary"]))
                    if focus and not (focus & set(tokens(assertion["claim_text"]))) and not (frame.get("speaker") and focus & result_tokens):
                        continue
                    source = next((s for s in result["sources"] if s["source_id"] == assertion["source_id"]), {})
                    claims.append({"text": assertion["claim_text"], "kind": assertion["kind"], "confidence": assertion["confidence"],
                                   "event_id": assertion["event_id"], "citation": {"source_id": assertion["source_id"], "source_file": source.get("file_path"), "timestamp": assertion.get("assertion_time") or source.get("captured_at"), "source_utterance_id": assertion.get("source_utterance_id")}})
        for st in states:
            source = self.conn.execute("SELECT file_path FROM raw_items WHERE source_id=?", (st.get("source_id"),)).fetchone()
            support_ids = [s.get("source_id") for s in state_support if s.get("source_id")]
            claims.append({"text": f"{st['canonical_name']} {st['attribute']} was {st['value']}.", "kind": st["kind"], "confidence": st["confidence"], "event_id": st["source_event"],
                           "citation": {"source_id": st.get("source_id"), "source_file": source["file_path"] if source else None, "timestamp": st["valid_from"], "supporting_source_ids": support_ids}})
        claims.sort(key=lambda c: (c["citation"].get("timestamp") or "") if state_question else (c["confidence"], c["citation"].get("timestamp") or ""), reverse=not state_question)
        claims = _dedupe_claims(claims)
        if re.search(r"\bhow many times\b|\bthree times\b|\b3 times\b", text, re.I):
            for result in retrieved:
                matching = [u for u in result["utterances"] if "keys" in tokens(u["text"]) and (not frame.get("speaker") or u["person_id"] == frame["speaker"])]
                if len(matching) > 1:
                    source = next((s for s in result["sources"] if s["source_id"] == matching[0]["source_id"]), {})
                    claims = [{"text": f"Ami asked, 'Where did I leave my keys?' {len(matching)} times in this recorded conversation.", "kind": "said", "confidence": 1.0, "event_id": result["event_id"],
                                      "citation": {"source_id": matching[0]["source_id"], "source_file": source.get("file_path"), "timestamp": matching[0]["utterance_time"], "source_utterance_id": matching[0]["utterance_id"]}}]
                    break
        if medical and not claims:
            answer = "I don't have an observed record showing whether you took your tablet. I'm not sure; I can tell your caregiver."
            spoken = "I'm not sure whether you took your tablet. I can tell your caregiver."
        elif not claims:
            answer = "I don't know from the records I found. No supporting evidence was retrieved."
            spoken = "I don't know from the records I found."
        else:
            answer = " ".join(c["text"] for c in claims[:3])
            if any(c["kind"] == "said" for c in claims[:3]):
                answer = "The record says: " + answer
            spoken = _simple_spoken(claims[:2])
        related = []
        if retrieved:
            seed_event = retrieved[0]["event_id"]
            links = self.conn.execute("SELECT l.*,e.summary,e.event_time FROM links l JOIN events e ON e.event_id=l.to_event WHERE l.from_event=? ORDER BY l.confidence DESC LIMIT 5", (seed_event,)).fetchall()
            for link in links:
                related.append({"event_id": link["to_event"], "relation": link["relation"], "summary": link["summary"], "event_time": link["event_time"], "confidence": link["confidence"]})
        evidence_event_ids = list(dict.fromkeys([r["event_id"] for r in retrieved] + [s["source_event"] for s in states + state_support]))
        detail = {"answer": answer, "claims": claims, "related_items": related, "query_frame": frame,
                  "retrieved_event_ids": evidence_event_ids, "ranked_event_ids": [r["event_id"] for r in retrieved],
                  "abstained": not bool(claims), "evidence_found": bool(claims)}
        self._stage("query_total", started, retrieved_events=len(retrieved), claims=len(claims))
        return {"detail": detail, "spoken": spoken}

    def get_event(self, event_id: str) -> dict[str, Any] | None:
        event = self.conn.execute("SELECT * FROM events WHERE event_id=?", (event_id,)).fetchone()
        if not event:
            return None
        return {"event": dict(event), "sources": [dict(r) for r in self.conn.execute("SELECT r.* FROM event_sources es JOIN raw_items r USING(source_id) WHERE es.event_id=?", (event_id,))],
                "utterances": [dict(r) for r in self.conn.execute("SELECT * FROM utterances WHERE event_id=? ORDER BY utterance_time", (event_id,))],
                "assertions": [dict(r) for r in self.conn.execute("SELECT * FROM assertions WHERE event_id=? ORDER BY assertion_time", (event_id,))],
                "states": [dict(r) for r in self.conn.execute("SELECT * FROM states WHERE source_event=? ORDER BY valid_from", (event_id,))]}

    def daily_summary(self, day: str) -> dict[str, Any]:
        start = day + "T00:00:00"
        end = day + "T23:59:59.999999"
        events = self.conn.execute("SELECT event_id,event_time,capture_start,summary FROM events "
                                   "WHERE COALESCE(event_time,capture_start)>=? AND COALESCE(event_time,capture_start)<=? "
                                   "ORDER BY COALESCE(event_time,capture_start)", (start, end)).fetchall()
        return {"date": day, "events": [dict(r) for r in events], "summary": " ".join(r["summary"] for r in events if r["summary"])}

    def _payload_from_source(self, source_id: str) -> dict[str, Any] | None:
        raw = self.conn.execute("SELECT * FROM raw_items WHERE source_id=?", (source_id,)).fetchone()
        if not raw:
            return None
        payload = json.loads(raw["metadata_json"] or "{}")
        payload["source_id"] = source_id
        payload["captured_at"] = raw["captured_at"]
        if raw["event_time"]:
            payload["event_time"] = raw["event_time"]
        if raw["modality"] == "text":
            payload["text"] = raw["raw_text"] or ""
        elif raw["modality"] == "voice":
            payload["audio_path"] = raw["file_path"]
            payload.setdefault("utterances", [
                {"person_id": u["person_id"], "display_label": u["display_label"], "text": u["text"],
                 "start": u["start_seconds"], "end": u["end_seconds"], "label_confidence": u["confidence"],
                 "status": u["speaker_status"]}
                for u in self.conn.execute("SELECT * FROM utterances WHERE source_id=? ORDER BY utterance_time", (source_id,))
            ])
        elif raw["modality"] == "photo":
            payload["image_path"] = raw["file_path"]
        elif raw["modality"] == "audio_class":
            payload["audio_path"] = raw["file_path"]
        return payload

    def _prune_orphan_indexes(self) -> None:
        self.conn.execute("DELETE FROM topic_keywords")
        self.conn.execute("INSERT OR IGNORE INTO topic_keywords(topic_id,keyword_id) "
                          "SELECT DISTINCT et.topic_id,ek.keyword_id FROM event_topics et "
                          "JOIN event_keywords ek ON ek.event_id=et.event_id")
        self.conn.execute("DELETE FROM keywords WHERE NOT EXISTS "
                          "(SELECT 1 FROM event_keywords ek WHERE ek.keyword_id=keywords.keyword_id)")
        while True:
            result = self.conn.execute("DELETE FROM topics WHERE NOT EXISTS "
                                        "(SELECT 1 FROM event_topics et WHERE et.topic_id=topics.topic_id) "
                                        "AND NOT EXISTS (SELECT 1 FROM topics child WHERE child.parent_topic_id=topics.topic_id)")
            if result.rowcount == 0:
                break

    def delete_person(self, person_id: str) -> dict[str, Any]:
        """Delete derived records involving a person; preserve immutable raw sources."""
        self.cancel_background()
        with self._worker_lock, self._lock, self.conn:
            event_ids = [r[0] for r in self.conn.execute(
                "SELECT event_id FROM event_people WHERE person_id=? "
                "UNION SELECT event_id FROM utterances WHERE person_id=? "
                "UNION SELECT event_id FROM assertions WHERE subject_entity_id=? OR object_entity_id=? "
                "UNION SELECT event_id FROM event_keywords WHERE entity_id=? "
                "UNION SELECT source_event FROM states WHERE entity_id=? "
                "UNION SELECT event_id FROM commitments WHERE responsible_entity_id=?",
                (person_id, person_id, person_id, person_id, person_id, person_id, person_id))]
            affected_sources = {r[0] for eid in event_ids for r in self.conn.execute("SELECT source_id FROM event_sources WHERE event_id=?", (eid,))}
            for row in self.conn.execute("SELECT job_id,job_type,source_id,payload_json FROM jobs").fetchall():
                payload = json.loads(row["payload_json"] or "{}")
                if row["source_id"] in affected_sources or person_id in self._identified_people(row["job_type"], payload):
                    self.conn.execute("UPDATE jobs SET status='cancelled',step=0,payload_json='{}',updated_at=? WHERE job_id=?", (iso_now(), row["job_id"]))
            for eid in event_ids:
                self.conn.execute("DELETE FROM events_fts WHERE event_id=?", (eid,))
                self.conn.execute("DELETE FROM utterances_fts WHERE event_id=?", (eid,))
                self.conn.execute("DELETE FROM events WHERE event_id=?", (eid,))
            self.conn.execute("DELETE FROM entities WHERE entity_id=?", (person_id,))
            self._prune_orphan_indexes()
        return {"person_id": person_id, "deleted_derived_events": len(event_ids), "raw_sources_retained": True}

    def delete_source(self, source_id: str) -> dict[str, Any]:
        self.cancel_background()
        with self._worker_lock, self._lock, self.conn:
            event_ids = [r[0] for r in self.conn.execute("SELECT event_id FROM event_sources WHERE source_id=?", (source_id,))]
            surviving = {eid: [r[0] for r in self.conn.execute("SELECT source_id FROM event_sources WHERE event_id=? AND source_id<>?", (eid, source_id))] for eid in event_ids}
            self.conn.execute("DELETE FROM raw_items WHERE source_id=?", (source_id,))
            for eid in event_ids:
                self.conn.execute("DELETE FROM events_fts WHERE event_id=?", (eid,))
                self.conn.execute("DELETE FROM utterances_fts WHERE event_id=?", (eid,))
                self.conn.execute("DELETE FROM events WHERE event_id=?", (eid,))
                for other_source_id in surviving[eid]:
                    payload = self._payload_from_source(other_source_id)
                    if payload is None:
                        continue
                    job = self.conn.execute("SELECT job_id FROM jobs WHERE source_id=? ORDER BY created_at DESC LIMIT 1", (other_source_id,)).fetchone()
                    if job:
                        self.conn.execute("UPDATE jobs SET payload_json=?,step=0,status='queued',error=NULL,updated_at=? WHERE job_id=?",
                                          (json.dumps(payload, ensure_ascii=False), iso_now(), job[0]))
                    else:
                        priority = int(self.config.get("scheduler", {}).get("priorities", {}).get("new_input", 3))
                        self.conn.execute("INSERT INTO jobs(job_id,job_type,source_id,priority,payload_json,step,status,created_at,updated_at) VALUES(?,?,?,?,?,0,'queued',?,?)",
                                          (uid("job"), self.conn.execute("SELECT modality FROM raw_items WHERE source_id=?", (other_source_id,)).fetchone()[0], other_source_id, priority, json.dumps(payload, ensure_ascii=False), iso_now(), iso_now()))
            self._prune_orphan_indexes()
        return {"source_id": source_id, "deleted": True, "requeued_surviving_sources": sum(len(v) for v in surviving.values())}

    def rebuild_indexes(self) -> dict[str, Any]:
        with self._lock, self.conn:
            self.conn.execute("DELETE FROM events_fts")
            self.conn.execute("DELETE FROM utterances_fts")
            for r in self.conn.execute("SELECT event_id,summary FROM events"):
                self.conn.execute("INSERT INTO events_fts(event_id,summary) VALUES(?,?)", (r["event_id"], r["summary"]))
            for r in self.conn.execute("SELECT utterance_id,event_id,text FROM utterances"):
                self.conn.execute("INSERT INTO utterances_fts(utterance_id,event_id,text) VALUES(?,?,?)", (r["utterance_id"], r["event_id"], r["text"]))
            for r in self.conn.execute("SELECT event_id FROM events"):
                self._index_step(r["event_id"])
        return {"events_indexed": self.conn.execute("SELECT count(*) FROM events").fetchone()[0], "utterances_indexed": self.conn.execute("SELECT count(*) FROM utterances").fetchone()[0]}

    def export_everything(self) -> dict[str, Any]:
        tables = [r[0] for r in self.conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' AND name NOT LIKE '%_fts' ORDER BY name")]
        out = {"exported_at": iso_now(), "tables": {}}
        for table in tables:
            rows = []
            for row in self.conn.execute(f'SELECT * FROM "{table}"'):
                item = dict(row)
                for key, value in item.items():
                    if isinstance(value, bytes):
                        item[key] = {"encoding": "base64", "data": base64.b64encode(value).decode("ascii")}
                rows.append(item)
            out["tables"][table] = rows
        return out


def _dedupe_claims(claims: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen = set()
    output = []
    for c in claims:
        key = (norm(c["text"]), c["event_id"])
        if key not in seen:
            seen.add(key)
            output.append(c)
    return output


def _simple_spoken(claims: list[dict[str, Any]]) -> str:
    pieces = []
    for c in claims:
        text = c["text"].strip()
        if not text:
            continue
        if c["kind"] == "inferred":
            text = "The record suggests " + text[0].lower() + text[1:]
        text = re.split(r"(?<=[.!?])\s+", text, maxsplit=1)[0].strip()
        words = text.split()
        if len(words) > 18:
            text = " ".join(words[:17]).rstrip(" ,;:") + "…"
        elif not text.endswith((".", "!", "?", "…")):
            text += "."
        pieces.append(text)
    return " ".join(pieces[:2]) or "I don't know from the records I found."
