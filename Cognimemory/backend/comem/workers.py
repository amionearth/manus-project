"""Background workers: run priority jobs with checkpoints and cooperative pause."""
from __future__ import annotations

import json
import threading
import time
import traceback
from typing import Any, Callable

from . import jobs, person_folders
from .adapters.face import FaceAdapter
from .adapters.memory import MemoryAdapter
from .adapters.voice import VoiceAdapter
from .capture import CaptureGateway
from .config import Config
from .db import Store
from .ids import iso, new_id, utc_now
from .registry import PersonRegistry


class WorkerPool:
    def __init__(self, cfg: Config, store: Store, registry: PersonRegistry,
                 gateway: CaptureGateway, voice: VoiceAdapter, face: FaceAdapter,
                 memory: MemoryAdapter, reminders: Any = None):
        self.cfg = cfg
        self.store = store
        self.registry = registry
        self.gateway = gateway
        self.voice = voice
        self.face = face
        self.memory = memory
        self.reminders = reminders
        self.workers = int(self.cfg.get("scheduler.workers", 2))
        self.poll = float(self.cfg.get("scheduler.poll_seconds", 1.0))
        self.lease = int(self.cfg.get("scheduler.lease_seconds", 120))
        self._threads: list[threading.Thread] = []
        self._stop = threading.Event()
        self._handlers: dict[str, Callable[[dict[str, Any], dict[str, Any]], dict[str, Any]]] = {
            "voice.process": self._voice_process,
            "face.process": self._face_process,
            "memory.background": self._memory_background,
            "memory.index": self._memory_background,
            "people.sync": self._people_sync,
        }

    # -- lifecycle -------------------------------------------------------
    def start(self) -> None:
        self._stop.clear()
        for i in range(self.workers):
            t = threading.Thread(target=self._loop, name=f"comem-worker-{i}", daemon=True)
            t.start()
            self._threads.append(t)

    def stop(self, timeout: float = 10.0) -> None:
        self._stop.set()
        for t in self._threads:
            t.join(timeout=timeout)
        self._threads.clear()

    def _loop(self) -> None:
        name = threading.current_thread().name
        while not self._stop.is_set():
            if jobs.LIVE.active or jobs.background_paused():
                # Live request running, or the user paused background AI.
                time.sleep(self.poll)
                continue
            try:
                jobs.requeue_expired_leases(self.store)
                job = jobs.claim_next(self.store, name, self.lease)
            except Exception:
                job = None
            if not job:
                time.sleep(self.poll)
                continue
            self._run(job)

    def _run(self, job: dict[str, Any]) -> None:
        job_id = job["job_id"]
        handler = self._handlers.get(job["job_type"])
        if handler is None:
            jobs.fail(self.store, job_id, f"no handler for {job['job_type']}")
            return
        payload = json.loads(job["payload_json"] or "{}")
        checkpoint = json.loads(job["checkpoint_json"] or "{}")
        hb_stop = threading.Event()
        hb = threading.Thread(target=self._heartbeat_loop, args=(job_id, hb_stop), daemon=True)
        hb.start()
        try:
            result = handler(payload, checkpoint)
            jobs.complete(self.store, job_id, result)
        except Exception as exc:  # keep the worker alive, record the failure
            detail = f"{type(exc).__name__}: {exc}"
            state = jobs.fail(self.store, job_id, detail + "\n" + traceback.format_exc(limit=3))
            self.store.audit("job.failed", object_type="job", object_id=job_id,
                             detail={"error": detail, "state": state})
        finally:
            hb_stop.set()
            hb.join(timeout=1.0)

    def _heartbeat_loop(self, job_id: str, stop: threading.Event) -> None:
        while not stop.wait(max(1.0, self.lease / 3)):
            try:
                jobs.heartbeat(self.store, job_id, self.lease)
            except Exception:
                return

    # -- handlers --------------------------------------------------------
    def _voice_process(self, payload: dict[str, Any], checkpoint: dict[str, Any]) -> dict[str, Any]:
        source_id = payload["source_id"]
        source = self.gateway.get(source_id)
        if not source:
            raise ValueError(f"unknown source {source_id}")
        media = self.gateway.resolve_media(source_id)
        if not self.voice.available():
            raise RuntimeError("voice_labeler is not available")
        result = self.voice.process(media, captured_at=source["captured_at"], output_path=None)
        event_ids = source.get("event_ids") or []
        if not event_ids:
            raise ValueError("source is not attached to an event")
        event_id = event_ids[0]
        mapped = self._store_voice_result(event_id, source_id, result)
        if self.reminders is not None:
            for utt in mapped["memory_payload"]["utterances"]:
                try:
                    self.reminders.from_utterance(
                        utt["text"], event_id=event_id, utterance_id=utt["utterance_id"],
                        created_by="auto")
                except Exception as exc:
                    self.store.audit("reminder.extract_failed", object_type="utterance",
                                     object_id=utt["utterance_id"], detail={"error": str(exc)})
        try:
            memory_source = self.memory.ingest_voice(mapped["memory_payload"])
            self.store.execute("UPDATE events SET memory_event_id=?, updated_at=? WHERE event_id=?",
                               (memory_source, iso(utc_now()), event_id))
            jobs.enqueue(self.store, "memory.background", {"source_id": source_id},
                         jobs.P5_MEMORY_CONSTRUCTION, idempotency_key=f"membg:{source_id}")
        except Exception as exc:
            self.store.audit("memory.ingest_failed", object_type="source", object_id=source_id,
                             detail={"error": str(exc)})
        self._summarize_event(event_id)
        return {"event_id": event_id, "speakers": len(result.get("speakers", [])),
                "utterances": len(mapped["memory_payload"]["utterances"])}

    def _store_voice_result(self, event_id: str, source_id: str, result: dict[str, Any]) -> dict[str, Any]:
        memory_utterances = []
        for speaker in result.get("speakers", []):
            person_id = None
            external = speaker.get("person_id")
            if speaker.get("status") == "identified" and external:
                person_id = self.registry.resolve("voice", external, confirmed_only=False)
                if person_id is None:
                    # Never confirm by name alone: create a candidate person instead.
                    name = speaker.get("name") or ""
                    person_id = self._candidate_person(name, speaker.get("relation", ""))
                    self.registry.link(person_id, "voice", external, external_label=name,
                                       confidence=float(speaker.get("match_score") or 0.0),
                                       status="candidate")
                self.store.execute(
                    "INSERT OR IGNORE INTO event_people(event_id, person_id, status, confidence, source_id)"
                    " VALUES (?,?,?,?,?)",
                    (event_id, person_id, "identified", float(speaker.get("match_score") or 0.0), source_id))
            for utt in result.get("utterances", []):
                if utt.get("speaker_key") != speaker.get("speaker_key"):
                    continue
                utt_id = new_id("utterance")
                self.store.execute(
                    "INSERT INTO utterances(utterance_id, event_id, source_id, person_id, display_label,"
                    " speaker_status, text, start_s, end_s, confidence, speaker_key)"
                    " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (utt_id, event_id, source_id, person_id, utt.get("display_label", ""),
                     speaker.get("status", "unknown"), utt.get("text", ""), utt.get("start"),
                     utt.get("end"), float(utt.get("label_confidence") or 0.0),
                     speaker.get("speaker_key", "")))
                memory_utterances.append({
                    "utterance_id": utt_id,
                    "person_id": person_id,
                    "display_label": utt.get("display_label", ""),
                    "text": utt.get("text", ""),
                    "start": float(utt.get("start") or 0.0),
                    "end": float(utt.get("end") or 0.0),
                    "label_confidence": float(utt.get("label_confidence") or 0.0),
                    "status": speaker.get("status", "unknown"),
                })
        source = self.gateway.get(source_id)
        memory_payload = {
            "source_id": source_id,
            "audio_path": str(self.gateway.resolve_media(source_id)),
            "captured_at": source["captured_at"],
            "utterances": memory_utterances,
        }
        return {"memory_payload": memory_payload}

    def _summarize_event(self, event_id: str) -> None:
        """Deterministic extractive summary: speaker labels + first sentences.

        No LLM is used here on purpose: the summary must be reproducible and
        must never invent content that is not in the transcript.
        """
        event = self.store.one("SELECT * FROM events WHERE event_id=?", (event_id,))
        if not event:
            return
        rows = self.store.query(
            "SELECT display_label, text FROM utterances WHERE event_id=? ORDER BY start_s",
            (event_id,))
        people = self.store.query(
            "SELECT DISTINCT p.name AS display_name FROM event_people ep JOIN people p ON p.person_id=ep.person_id"
            " WHERE ep.event_id=? AND ep.status='identified'", (event_id,))
        names = [r["display_name"] for r in people if r["display_name"]]
        parts = []
        for row in rows:
            text = (row["text"] or "").strip()
            if not text:
                continue
            label = row["display_label"] or "Unknown speaker"
            parts.append(f"{label}: {text}")
        body = " ".join(parts)
        if len(body) > 600:
            body = body[:597].rsplit(" ", 1)[0] + "..."
        if not body:
            summary = event["summary"] or ""
        else:
            who = ", ".join(names) if names else "unidentified speakers"
            summary = f"Conversation with {who}. {body}"
        title = event["title"]
        if names and title in ("", "Capture"):
            title = "Conversation with " + ", ".join(names)
        self.store.execute(
            "UPDATE events SET summary=?, title=?, updated_at=? WHERE event_id=?",
            (summary, title, iso(utc_now()), event_id))
        self.store.execute("DELETE FROM events_fts WHERE event_id=?", (event_id,))
        self.store.execute("INSERT INTO events_fts(event_id, title, summary) VALUES (?,?,?)",
                           (event_id, title, summary))

    def _candidate_person(self, name: str, relation: str) -> str:
        matches = self.registry.find_by_name(name) if name else []
        if len(matches) == 1 and matches[0]["status"] == "confirmed":
            return matches[0]["person_id"]
        person = self.registry.create_person(name or "", relation, status="candidate", consent="unknown")
        return person["person_id"]

    def _face_process(self, payload: dict[str, Any], checkpoint: dict[str, Any]) -> dict[str, Any]:
        source_id = payload["source_id"]
        source = self.gateway.get(source_id)
        if not source:
            raise ValueError(f"unknown source {source_id}")
        media = self.gateway.resolve_media(source_id)
        if not self.face.available():
            raise RuntimeError("face_identifier is not available")
        result = self.face.identify(media, captured_at=source["captured_at"])
        event_ids = source.get("event_ids") or []
        event_id = event_ids[0] if event_ids else None
        faces = result.get("faces", [])
        for face in faces:
            person_id = None
            external = face.get("person_id")
            if face.get("status") == "identified" and external:
                person_id = self.registry.resolve("face", external, confirmed_only=False)
                if person_id is None:
                    person_id = self._candidate_person(face.get("name") or "", face.get("relation") or "")
                    self.registry.link(person_id, "face", external, external_label=face.get("name") or "",
                                       confidence=float(face.get("match_score") or face.get("confidence") or 0.0), status="candidate")
                if event_id:
                    self.store.execute(
                        "INSERT OR IGNORE INTO event_people(event_id, person_id, status, confidence, source_id)"
                        " VALUES (?,?,?,?,?)",
                        (event_id, person_id, "identified", float(face.get("match_score") or face.get("confidence") or 0.0), source_id))
            self.store.execute(
                "INSERT INTO face_sightings(sighting_id, source_id, event_id, person_id, external_id,"
                " status, confidence, bbox_json, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
                (new_id("face"), source_id, event_id, person_id, external, face.get("status", "unknown"),
                 float(face.get("match_score") or face.get("confidence") or 0.0), json.dumps(face.get("bbox") or []), iso(utc_now())))
        try:
            self.memory.ingest_face({
                "source_id": source_id,
                "image_path": str(media),
                "captured_at": source["captured_at"],
                "faces": [{
                    "person_id": self.registry.resolve("face", f.get("person_id"), confirmed_only=False)
                    if f.get("person_id") else None,
                    "status": f.get("status", "unknown"),
                    "confidence": float(f.get("confidence") or 0.0),
                    "name": f.get("name"),
                } for f in faces],
            })
        except Exception as exc:
            self.store.audit("memory.face_ingest_failed", object_type="source", object_id=source_id,
                             detail={"error": str(exc)})
        return {"faces": len(faces)}

    def _memory_background(self, payload: dict[str, Any], checkpoint: dict[str, Any]) -> dict[str, Any]:
        return self.memory.run_background(budget_seconds=2.0)

    def _people_sync(self, payload: dict[str, Any], checkpoint: dict[str, Any]) -> dict[str, Any]:
        return person_folders.sync_all(self.cfg, self.store)

