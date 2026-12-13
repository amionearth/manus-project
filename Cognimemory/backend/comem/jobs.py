"""Persistent, checkpointed, priority job queue (P0 highest .. P7 lowest)."""
from __future__ import annotations

import json
import threading
from datetime import timedelta
from typing import Any

from .db import Store
from .ids import iso, new_id, parse_iso, utc_now

P0_LIVE = 0
P1_URGENT_NOTIFICATION = 1
P2_FAMILY_SESSION = 2
P3_DURABLE_CAPTURE = 3
P4_MEDIA_UNDERSTANDING = 4
P5_MEMORY_CONSTRUCTION = 5
P6_CONSOLIDATION = 6
P7_MAINTENANCE = 7

PRIORITY_NAMES = {
    0: "P0 live request", 1: "P1 due notification", 2: "P2 family session",
    3: "P3 durable capture", 4: "P4 media understanding", 5: "P5 memory construction",
    6: "P6 consolidation", 7: "P7 maintenance",
}


class LiveGate:
    """Set while a live (P0) request is being served; background workers pause."""

    def __init__(self) -> None:
        self.event = threading.Event()
        self._depth = 0
        self._lock = threading.Lock()

    def __enter__(self) -> "LiveGate":
        with self._lock:
            self._depth += 1
            self.event.set()
        return self

    def __exit__(self, *exc: Any) -> bool:
        with self._lock:
            self._depth -= 1
            if self._depth <= 0:
                self._depth = 0
                self.event.clear()
        return False

    @property
    def active(self) -> bool:
        return self.event.is_set()

    def wait_until_free(self, timeout: float | None = None) -> bool:
        """Block while a live request runs; returns True when background may run."""
        return self.event.wait(timeout) is False


LIVE = LiveGate()

# Set by the desktop app's "Pause Background AI" action. Unlike the live gate
# this is a user decision: workers stop claiming jobs, but the reminder
# scheduler keeps running so reminders are never lost by pausing inference.
BACKGROUND_PAUSED = threading.Event()


def background_paused() -> bool:
    return BACKGROUND_PAUSED.is_set()


def enqueue(store: Store, job_type: str, payload: dict[str, Any], priority: int,
            *, idempotency_key: str | None = None, max_attempts: int = 3) -> str:
    return enqueue_later(store, job_type, payload, priority, idempotency_key=idempotency_key,
                         max_attempts=max_attempts, run_after=None)


def enqueue_later(store: Store, job_type: str, payload: dict[str, Any], priority: int,
                  *, idempotency_key: str | None = None, max_attempts: int = 3,
                  run_after: str | None = None) -> str:
    if idempotency_key:
        row = store.one("SELECT job_id FROM jobs WHERE idempotency_key=?", (idempotency_key,))
        if row:
            return row["job_id"]
    job_id = new_id("job")
    now = iso(utc_now())
    try:
        store.execute(
            "INSERT INTO jobs(job_id, job_type, priority, payload_json, status, max_attempts,"
            " idempotency_key, created_at, updated_at, run_after) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (job_id, job_type, priority, json.dumps(payload, ensure_ascii=False), "queued",
             max_attempts, idempotency_key, now, now, run_after),
        )
    except Exception:
        # lost a race on the idempotency key: return the winner
        row = store.one("SELECT job_id FROM jobs WHERE idempotency_key=?", (idempotency_key,))
        if row:
            return row["job_id"]
        raise
    return job_id


def claim_next(store: Store, worker: str, lease_seconds: int = 120,
               allowed_max_priority: int = 7) -> dict[str, Any] | None:
    now = utc_now()
    now_s = iso(now)
    with store.transaction():
        rows = store.query(
            "SELECT * FROM jobs WHERE status='queued' AND priority<=?"
            " AND (run_after IS NULL OR run_after<=?)"
            " ORDER BY priority ASC, created_at ASC LIMIT 1",
            (allowed_max_priority, now_s),
        )
        if not rows:
            return None
        job = rows[0]
        store.execute(
            "UPDATE jobs SET status='running', worker=?, started_at=?, updated_at=?,"
            " attempts=attempts+1, lease_until=? WHERE job_id=? AND status='queued'",
            (worker, now_s, now_s, iso(now + timedelta(seconds=lease_seconds)), job["job_id"]),
        )
    row = store.one("SELECT * FROM jobs WHERE job_id=?", (job["job_id"],))
    return dict(row) if row else None


def heartbeat(store: Store, job_id: str, lease_seconds: int = 120) -> None:
    store.execute("UPDATE jobs SET lease_until=?, updated_at=? WHERE job_id=? AND status='running'",
                  (iso(utc_now() + timedelta(seconds=lease_seconds)), iso(utc_now()), job_id))


def checkpoint(store: Store, job_id: str, checkpoint: dict[str, Any]) -> None:
    store.execute("UPDATE jobs SET checkpoint_json=?, updated_at=? WHERE job_id=?",
                  (json.dumps(checkpoint, ensure_ascii=False), iso(utc_now()), job_id))


def complete(store: Store, job_id: str, result: dict[str, Any] | None = None) -> None:
    now = iso(utc_now())
    store.execute(
        "UPDATE jobs SET status='completed', finished_at=?, updated_at=?, checkpoint_json=?,"
        " lease_until=NULL, error=NULL WHERE job_id=?",
        (now, now, json.dumps(result or {}, ensure_ascii=False), job_id),
    )


def fail(store: Store, job_id: str, error: str) -> str:
    row = store.one("SELECT attempts, max_attempts FROM jobs WHERE job_id=?", (job_id,))
    attempts = row["attempts"] if row else 1
    max_attempts = row["max_attempts"] if row else 3
    now = iso(utc_now())
    if attempts < max_attempts:
        store.execute(
            "UPDATE jobs SET status='queued', error=?, updated_at=?, lease_until=NULL WHERE job_id=?",
            (error[:2000], now, job_id),
        )
        return "queued"
    store.execute(
        "UPDATE jobs SET status='failed', error=?, finished_at=?, updated_at=?, lease_until=NULL WHERE job_id=?",
        (error[:2000], now, now, job_id),
    )
    return "failed"


def pause(store: Store, job_id: str) -> None:
    store.execute("UPDATE jobs SET status='paused', updated_at=?, lease_until=NULL"
                  " WHERE job_id=? AND status IN ('queued','running')", (iso(utc_now()), job_id))


def resume(store: Store, job_id: str) -> None:
    store.execute("UPDATE jobs SET status='queued', updated_at=? WHERE job_id=? AND status='paused'",
                  (iso(utc_now()), job_id))


def cancel(store: Store, job_id: str) -> None:
    store.execute("UPDATE jobs SET status='cancelled', updated_at=? WHERE job_id=? AND status IN ('queued','paused')",
                  (iso(utc_now()), job_id))


def retry(store: Store, job_id: str) -> None:
    store.execute("UPDATE jobs SET status='queued', attempts=0, error=NULL, lease_until=NULL,"
                  " updated_at=? WHERE job_id=? AND status IN ('failed','cancelled')",
                  (iso(utc_now()), job_id))


def requeue_expired_leases(store: Store) -> int:
    """A worker that died leaves a running job; put it back after its lease expired."""
    now = iso(utc_now())
    rows = store.query("SELECT job_id FROM jobs WHERE status='running' AND lease_until IS NOT NULL AND lease_until<?",
                       (now,))
    for r in rows:
        fail(store, r["job_id"], "lease expired (worker died)")
    return len(rows)


def stats(store: Store) -> dict[str, Any]:
    rows = store.query("SELECT status, COUNT(*) AS n FROM jobs GROUP BY status")
    by_status = {r["status"]: r["n"] for r in rows}
    oldest = store.one("SELECT MIN(created_at) AS t FROM jobs WHERE status='queued'")
    return {"by_status": by_status, "oldest_queued": oldest["t"] if oldest else None}
