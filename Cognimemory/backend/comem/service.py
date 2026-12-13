"""Composition root: wires config, database, registry, adapters, workers, reminders, family."""
from __future__ import annotations

import json
import secrets
from pathlib import Path
from typing import Any

from . import __version__, jobs
from . import nightly
from .adapters.face import FaceAdapter
from .adapters.memory import MemoryAdapter
from .adapters.voice import VoiceAdapter
from .assistant import LiveAssistant
from .capture import CaptureGateway
from .chat import ChatService
from .config import Config
from .db import Store
from .family import FamilyService
from .ids import iso, parse_iso, utc_now
from .live_stt import LiveSTT
from .pairing import PairingService
from .registry import PersonRegistry
from .reminders import ReminderService
from .workers import WorkerPool


class ComemService:
    def __init__(self, config_path: str | Path | None = None, *, start_background: bool = True):
        self.cfg = Config.load(config_path)
        self.store = Store(self.cfg.db_path)
        self.registry = PersonRegistry(self.store)
        self.gateway = CaptureGateway(self.cfg, self.store)
        self.voice = VoiceAdapter(self.cfg)
        self.face = FaceAdapter(self.cfg)
        self.memory = MemoryAdapter(self.cfg)
        self.reminders = ReminderService(self.cfg, self.store)
        self.family = FamilyService(self.cfg, self.store)
        self.pairing = PairingService(self.cfg, self.store)
        self.assistant = LiveAssistant(self.cfg, self.store, self.memory, self.reminders, self.registry)
        self.chat = ChatService(self.cfg, self.store, self.memory, self.registry,
                                self.reminders, assistant=self.assistant)
        self.live_stt = LiveSTT(self.cfg)
        self.pool = WorkerPool(self.cfg, self.store, self.registry, self.gateway,
                               self.voice, self.face, self.memory, self.reminders)
        self.family.ensure_admin()
        self.device_key = self._device_key()
        if start_background:
            self.pool.start()
            self.reminders.start()
            self._queue_nightly_sync()

    def _queue_nightly_sync(self) -> None:
        """Keep the per-person folders current; after a restart the job is queued again."""
        try:
            run_after = nightly.run_after_for_new_media(self.cfg, self.store)
            jobs.enqueue_later(self.store, "people.sync", {}, jobs.P6_CONSOLIDATION,
                               idempotency_key=f"people-sync:{utc_now().strftime('%Y-%m-%d')}",
                               run_after=run_after)
        except Exception:
            pass

    # -- lifecycle -------------------------------------------------------
    def stop(self) -> None:
        self.pool.stop()
        self.reminders.stop()
        self.face.close()
        self.memory.close()
        self.store.close()

    def _device_key(self) -> str:
        key = self.store.setting("device_key")
        if not key:
            key = secrets.token_urlsafe(24)
            self.store.set_setting("device_key", key)
        return key

    # -- capture ---------------------------------------------------------
    def capture(self, *, device_id: str, modality: str, filename: str, data: bytes,
                captured_at: str, timezone_name: str | None = None,
                metadata: dict[str, Any] | None = None) -> dict[str, Any]:
        return self.gateway.save(device_id=device_id, modality=modality, filename=filename,
                                 data=data, captured_at=captured_at,
                                 timezone_name=timezone_name, metadata=metadata)

    def ask_voice(self, *, data: bytes, filename: str, captured_at: str,
                  device_id: str = "phone") -> dict[str, Any]:
        env = self.capture(device_id=device_id, modality="audio", filename=filename, data=data,
                           captured_at=captured_at, metadata={"purpose": "live_question"})
        media = self.gateway.resolve_media(env["source_id"])
        stt = self.live_stt.transcribe(media)
        if not stt["text"]:
            return {"question": "", "spoken_answer": "I didn't hear a question. Please try again.",
                    "abstained": True, "stt": stt}
        question = stt["text"].strip()
        looks_like_question = ("?" in question or len(question.split()) <= 25)
        if len(question) > 160 or not looks_like_question:
            # A long clip is a conversation, not a question; asking memory_core about it
            # would produce a meaningless answer.
            return {"question": question,
                    "spoken_answer": "That sounded like more than a question. "
                                     "Please ask me one short question.",
                    "abstained": True, "stt": stt}
        answer = self.assistant.ask(question)
        answer["stt"] = stt
        return answer

    # -- read views ------------------------------------------------------
    def list_events(self, *, limit: int = 50, person_id: str | None = None,
                    day: str | None = None) -> list[dict[str, Any]]:
        sql = ("SELECT e.*, (SELECT COUNT(*) FROM event_sources s WHERE s.event_id=e.event_id) AS sources,"
               " (SELECT COUNT(*) FROM event_people p WHERE p.event_id=e.event_id) AS people"
               " FROM events e")
        where, params = [], []
        if person_id:
            sql += " JOIN event_people ep ON ep.event_id=e.event_id"
            where.append("ep.person_id=?")
            params.append(person_id)
        if day:
            where.append("substr(e.occurred_at,1,10)=?")
            params.append(day)
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY e.occurred_at DESC LIMIT ?"
        params.append(limit)
        return [dict(r) for r in self.store.query(sql, params)]

    def event_detail(self, event_id: str) -> dict[str, Any] | None:
        ev = self.store.one("SELECT * FROM events WHERE event_id=?", (event_id,))
        if not ev:
            return None
        out = dict(ev)
        out["sources"] = [dict(r) for r in self.store.query(
            "SELECT c.source_id, c.modality, c.captured_at, c.media_path, c.sha256, c.device_id, es.role"
            " FROM event_sources es JOIN captures c ON c.source_id=es.source_id"
            " WHERE es.event_id=? ORDER BY c.captured_at", (event_id,))]
        out["people"] = [dict(r) for r in self.store.query(
            "SELECT p.person_id, p.name, p.relation, p.status, ep.status AS event_status, ep.confidence"
            " FROM event_people ep JOIN people p ON p.person_id=ep.person_id"
            " WHERE ep.event_id=?", (event_id,))]
        out["utterances"] = [dict(r) for r in self.store.query(
            "SELECT u.*, p.name FROM utterances u LEFT JOIN people p ON p.person_id=u.person_id"
            " WHERE u.event_id=? ORDER BY u.start_s", (event_id,))]
        out["faces"] = [dict(r) for r in self.store.query(
            "SELECT f.*, p.name FROM face_sightings f LEFT JOIN people p ON p.person_id=f.person_id"
            " WHERE f.event_id=?", (event_id,))]
        out["tasks"] = [dict(r) for r in self.store.query(
            "SELECT * FROM tasks WHERE source_event_id=?", (event_id,))]
        return out

    def dashboard(self) -> dict[str, Any]:
        tz = self.assistant.tz
        today = utc_now().astimezone(tz).strftime("%Y-%m-%d")

        def local_day(value: str | None) -> str:
            parsed = parse_iso(value) if value else None
            return parsed.astimezone(tz).strftime("%Y-%m-%d") if parsed else ""

        today_events = [dict(r) for r in self.store.query(
            "SELECT * FROM events ORDER BY occurred_at DESC LIMIT 60")
            if local_day(r["occurred_at"]) == today][:6]
        open_tasks = self.reminders.list_tasks(status="pending", limit=5)
        needs_sched = self.reminders.list_tasks(status="needs_scheduling", limit=5)
        unknown = self.store.query("SELECT COUNT(*) AS n FROM people WHERE status='unknown'")[0]["n"]
        pending_msgs = sum(1 for r in self.store.query(
            "SELECT role, created_at FROM messages ORDER BY created_at DESC LIMIT 200")
            if local_day(r["created_at"]) == today)
        last_capture = self.store.one("SELECT MAX(received_at) AS t FROM captures")
        job_stats = jobs.stats(self.store)
        return {
            "today": today,
            "today_events": today_events,
            "open_tasks": open_tasks,
            "needs_scheduling": needs_sched,
            "unknown_people": unknown,
            "family_messages_today": pending_msgs,
            "last_capture_at": last_capture["t"] if last_capture else None,
            "jobs": job_stats,
            "background_paused": jobs.LIVE.active,
            "phone_connected": False,  # no persistent phone session in v1; updated by the capture client
        }

    def models_status(self) -> dict[str, Any]:
        def size_mb(p: Path) -> float | None:
            try:
                return round(sum(f.stat().st_size for f in p.rglob("*") if f.is_file()) / 1e6, 1)
            except Exception:
                return None
        return {
            "voice_labeler": {"available": self.voice.available(),
                              "path": str(self.voice.module_dir),
                              "size_mb": size_mb(self.voice.module_dir / "voice_labeler")},
            "face_identifier": {"available": self.face.available(),
                                "path": str(self.face.module_dir),
                                "models_size_mb": size_mb(self.face.module_dir / "models")},
            "memory_core": {"available": self.memory.available(),
                            "path": str(self.memory.module_dir)},
            "live_stt": {"available": self.live_stt.available(),
                         "model": "faster-whisper small int8",
                         "loaded": self.live_stt._model is not None},
            # Shown only to authenticated caregivers; the phone client uses it to upload.
            "device_key": self.device_key,
        }

    def health(self) -> dict[str, Any]:
        return {
            "module": "COMEM",
            "version": __version__,
            "db": str(self.cfg.db_path),
            "time": iso(utc_now()),
            "jobs": jobs.stats(self.store),
            "background_paused": jobs.LIVE.active,
            "modules": {k: v.get("available") for k, v in self.models_status().items()
                        if isinstance(v, dict)},
        }

    def export_audit(self) -> list[dict[str, Any]]:
        return [dict(r) for r in self.store.query("SELECT * FROM audit ORDER BY at DESC LIMIT 500")]
