"""Capture gateway: media is written durably before any AI work starts."""
from __future__ import annotations

import json
import os
import re
import shutil
from datetime import timedelta
from pathlib import Path
from typing import Any

from . import contracts, jobs
from .config import Config
from .db import Store
from .ids import envelope, iso, new_id, parse_iso, sha256_bytes, utc_now

AUDIO_EXT = {".wav", ".flac", ".ogg", ".m4a", ".mp3", ".webm", ".aac", ".opus"}
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff"}
SAFE_EXT = AUDIO_EXT | IMAGE_EXT


class CaptureError(ValueError):
    pass


class CaptureGateway:
    def __init__(self, cfg: Config, store: Store):
        self.cfg = cfg
        self.store = store
        self.window = timedelta(minutes=int(cfg.get("capture.event_window_minutes", 10)))

    # -- helpers ---------------------------------------------------------
    def _ext(self, filename: str) -> str:
        ext = Path(filename).suffix.lower()
        if ext not in SAFE_EXT:
            raise CaptureError(f"unsupported file type: {ext or '(none)'}")
        return ext

    def _relative(self, path: Path) -> str:
        return path.resolve().relative_to(self.cfg.media_root.resolve()).as_posix()

    def resolve_media(self, source_id: str) -> Path:
        row = self.store.one("SELECT media_path FROM captures WHERE source_id=?", (source_id,))
        if not row or not row["media_path"]:
            raise CaptureError("source has no media")
        p = (self.cfg.media_root / row["media_path"]).resolve()
        root = self.cfg.media_root.resolve()
        if root not in p.parents:
            raise CaptureError("media path escapes the media root")
        return p

    # -- capture ---------------------------------------------------------
    def save(self, *, device_id: str, modality: str, filename: str, data: bytes,
             captured_at: str, timezone_name: str | None = None, consent_context: str | None = None,
             metadata: dict[str, Any] | None = None) -> dict[str, Any]:
        if modality not in ("audio", "photo"):
            raise CaptureError("modality must be audio or photo")
        if parse_iso(captured_at) is None:
            raise CaptureError("captured_at must be an ISO-8601 timestamp with an explicit offset")
        tz = timezone_name or self.cfg.timezone_name
        max_bytes = int(float(self.cfg.get("media.max_upload_mb", 200)) * 1024 * 1024)
        if len(data) == 0:
            raise CaptureError("empty upload")
        if len(data) > max_bytes:
            raise CaptureError(f"file exceeds {max_bytes // (1024 * 1024)} MB")

        digest = sha256_bytes(data)
        dup = self.store.one("SELECT source_id FROM captures WHERE sha256=? ORDER BY created_at LIMIT 1",
                             (digest,))
        if dup:
            row = self.store.one("SELECT * FROM captures WHERE source_id=?", (dup["source_id"],))
            env = self._envelope_from_row(row)
            env["duplicate_of"] = dup["source_id"]
            ev = self.store.one("SELECT event_id FROM event_sources WHERE source_id=? LIMIT 1",
                                (dup["source_id"],))
            env["event_id"] = ev["event_id"] if ev else None
            self.store.audit("capture.duplicate", object_type="source", object_id=dup["source_id"],
                             detail={"sha256": digest})
            return env

        ext = self._ext(filename)
        source_id = new_id("source")
        capture_id = new_id("capture")
        now = utc_now()
        day_dir = self.cfg.media_root / now.strftime("%Y") / now.strftime("%m") / now.strftime("%d")
        day_dir.mkdir(parents=True, exist_ok=True)
        final = day_dir / f"{source_id}{ext}"
        tmp = final.with_suffix(final.suffix + ".part")
        with open(tmp, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, final)

        env = envelope(
            source_id=source_id, capture_id=capture_id, modality=modality,
            captured_at=captured_at, received_at=iso(now), timezone_name=tz,
            device_id=device_id or "unknown", media_path=self._relative(final),
            sha256=digest, consent_context=consent_context or "default-local-consent",
            metadata=metadata or {},
        )
        contracts.validate(env, "capture.created")

        with self.store.transaction():
            self.store.execute(
                "INSERT INTO captures(source_id, capture_id, device_id, modality, captured_at, received_at,"
                " timezone, media_path, sha256, consent_context, metadata_json, created_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (source_id, capture_id, env["device_id"], modality, captured_at, env["received_at"], tz,
                 env["media_path"], digest, env["consent_context"],
                 json.dumps(env["metadata"], ensure_ascii=False), iso(now)),
            )
        event_id = self.attach_to_event(source_id)
        self.store.audit("capture.created", object_type="source", object_id=source_id,
                         detail={"modality": modality, "bytes": len(data), "sha256": digest})
        self._enqueue_processing(source_id, modality)
        out = dict(env)
        out["event_id"] = event_id
        return out

    def _envelope_from_row(self, row: Any) -> dict[str, Any]:
        return envelope(
            source_id=row["source_id"], capture_id=row["capture_id"], modality=row["modality"],
            captured_at=row["captured_at"], received_at=row["received_at"], timezone_name=row["timezone"],
            device_id=row["device_id"], media_path=row["media_path"], sha256=row["sha256"],
            consent_context=row["consent_context"],
            metadata=json.loads(row["metadata_json"] or "{}"),
        )

    def get(self, source_id: str) -> dict[str, Any] | None:
        row = self.store.one("SELECT * FROM captures WHERE source_id=?", (source_id,))
        if not row:
            return None
        out = self._envelope_from_row(row)
        out["duplicate_of"] = row["duplicate_of"]
        out["event_ids"] = [r["event_id"] for r in self.store.query(
            "SELECT event_id FROM event_sources WHERE source_id=?", (source_id,))]
        return out

    # -- event grouping --------------------------------------------------
    def attach_to_event(self, source_id: str) -> str:
        row = self.store.one("SELECT * FROM captures WHERE source_id=?", (source_id,))
        if not row:
            raise CaptureError("unknown source")
        when = parse_iso(row["captured_at"])
        assert when is not None
        # Compare parsed instants, not strings: captures arrive in local offsets and
        # text notes are stored in UTC, so lexicographic BETWEEN would miss matches.
        candidates = []
        for ev in self.store.query(
                "SELECT * FROM events ORDER BY created_at DESC LIMIT 100"):
            occurred = parse_iso(ev["occurred_at"])
            if occurred and abs((occurred - when).total_seconds()) <= self.window.total_seconds():
                candidates.append(ev)
        candidates.sort(key=lambda e: e["occurred_at"])
        if candidates:
            event_id = candidates[0]["event_id"]
            self.store.execute(
                "INSERT OR IGNORE INTO event_sources(event_id, source_id, role) VALUES (?,?,?)",
                (event_id, source_id, row["modality"]))
            self.store.execute("UPDATE events SET updated_at=? WHERE event_id=?",
                               (iso(utc_now()), event_id))
        else:
            event_id = new_id("event")
            now = iso(utc_now())
            self.store.execute(
                "INSERT INTO events(event_id, occurred_at, title, summary, created_at, updated_at)"
                " VALUES (?,?,?,?,?,?)",
                (event_id, row["captured_at"], "", "", now, now))
            self.store.execute(
                "INSERT INTO event_sources(event_id, source_id, role) VALUES (?,?,?)",
                (event_id, source_id, row["modality"]))
        self._refresh_fts(event_id)
        return event_id

    def _refresh_fts(self, event_id: str) -> None:
        ev = self.store.one("SELECT * FROM events WHERE event_id=?", (event_id,))
        if not ev:
            return
        self.store.execute("DELETE FROM events_fts WHERE event_id=?", (event_id,))
        self.store.execute("INSERT INTO events_fts(event_id, title, summary) VALUES (?,?,?)",
                           (event_id, ev["title"], ev["summary"]))

    def _enqueue_processing(self, source_id: str, modality: str) -> None:
        if modality == "audio":
            jobs.enqueue(self.store, "voice.process", {"source_id": source_id},
                         jobs.P4_MEDIA_UNDERSTANDING, idempotency_key=f"voice:{source_id}")
        else:
            # Photos can be held for the overnight window so the computer stays quiet
            # during the day; the queue survives restarts because it lives in the DB.
            from . import nightly
            run_after = nightly.run_after_for_new_media(self.cfg, self.store)
            jobs.enqueue_later(self.store, "face.process", {"source_id": source_id},
                               jobs.P4_MEDIA_UNDERSTANDING, idempotency_key=f"face:{source_id}",
                               run_after=run_after)

    # -- text sources (family messages, notes) ---------------------------
    def save_text(self, *, text: str, role: str, captured_at: str | None = None,
                  device_id: str = "comem", metadata: dict[str, Any] | None = None) -> dict[str, Any]:
        now = utc_now()
        when = captured_at or iso(now)
        if parse_iso(when) is None:
            raise CaptureError("captured_at must include an offset")
        source_id = new_id("source")
        capture_id = new_id("capture")
        self.store.execute(
            "INSERT INTO captures(source_id, capture_id, device_id, modality, captured_at, received_at,"
            " timezone, media_path, sha256, consent_context, metadata_json, created_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (source_id, capture_id, device_id, "text", when, iso(now), self.cfg.timezone_name,
             None, sha256_bytes(text.encode()), "default-local-consent",
             json.dumps({"text": text, "role": role, **(metadata or {})}, ensure_ascii=False), iso(now)),
        )
        event_id = self.attach_to_event(source_id)
        event = self.store.one("SELECT title FROM events WHERE event_id=?", (event_id,))
        if event is not None and not event["title"]:
            label = "Note" if role in ("patient", "family", "caregiver") else "Message"
            title = text.strip().replace("\n", " ")[:70]
            self.store.execute("UPDATE events SET title=?, updated_at=? WHERE event_id=?",
                               (f"{label}: {title}", iso(now), event_id))
            self._refresh_fts(event_id)
        self.store.audit("text_source.created", object_type="source", object_id=source_id,
                         detail={"role": role, "chars": len(text)})
        return {"source_id": source_id, "event_id": event_id, "captured_at": when}

    # -- deletion --------------------------------------------------------
    def delete_source(self, source_id: str, *, actor: str | None = None, remove_file: bool = True) -> dict[str, Any]:
        row = self.store.one("SELECT * FROM captures WHERE source_id=?", (source_id,))
        if not row:
            raise CaptureError("unknown source")
        removed_file = False
        if remove_file and row["media_path"]:
            p = (self.cfg.media_root / row["media_path"]).resolve()
            if self.cfg.media_root.resolve() in p.parents and p.exists():
                p.unlink()
                removed_file = True
        self.store.execute("DELETE FROM captures WHERE source_id=?", (source_id,))
        self.store.audit("source.deleted", user_id=actor, object_type="source", object_id=source_id,
                         detail={"file_removed": removed_file})
        return {"source_id": source_id, "deleted": True, "file_removed": removed_file}
