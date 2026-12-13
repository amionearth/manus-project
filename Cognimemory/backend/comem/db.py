"""One canonical SQLite database for COMEM integration data.

Ownership:
  - memory_core owns episodes/sources/utterances/assertions (its own database).
  - face_identifier and voice_labeler keep their model-specific databases.
  - COMEM owns canonical people, identity mappings, captures/media, events,
    tasks/reminders, family users/messages, shares, jobs and the audit log.
"""
from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path
from typing import Any, Iterable

from .ids import iso, utc_now

SCHEMA_V1 = r"""
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS schema_migrations (
    version INTEGER PRIMARY KEY,
    applied_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS people (
    person_id TEXT PRIMARY KEY,
    name TEXT NOT NULL DEFAULT '',
    relation TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'confirmed'
        CHECK(status IN ('confirmed','candidate','unknown','blocked')),
    consent TEXT NOT NULL DEFAULT 'unknown',
    consent_source TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS person_aliases (
    alias_id INTEGER PRIMARY KEY AUTOINCREMENT,
    person_id TEXT NOT NULL REFERENCES people(person_id) ON DELETE CASCADE,
    alias TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(person_id, alias)
);
CREATE TABLE IF NOT EXISTS identity_links (
    link_id TEXT PRIMARY KEY,
    person_id TEXT NOT NULL REFERENCES people(person_id) ON DELETE CASCADE,
    module TEXT NOT NULL CHECK(module IN ('voice','face')),
    external_id TEXT NOT NULL,
    external_label TEXT NOT NULL DEFAULT '',
    confidence REAL NOT NULL DEFAULT 1.0,
    status TEXT NOT NULL DEFAULT 'candidate' CHECK(status IN ('candidate','confirmed','rejected')),
    confirmed_by TEXT,
    confirmed_at TEXT,
    created_at TEXT NOT NULL,
    UNIQUE(module, external_id)
);

CREATE TABLE IF NOT EXISTS captures (
    source_id TEXT PRIMARY KEY,
    capture_id TEXT NOT NULL,
    device_id TEXT NOT NULL DEFAULT 'unknown',
    modality TEXT NOT NULL,
    captured_at TEXT NOT NULL,
    received_at TEXT NOT NULL,
    timezone TEXT NOT NULL,
    media_path TEXT,
    sha256 TEXT,
    consent_context TEXT,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    duplicate_of TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_captures_sha ON captures(sha256);
CREATE INDEX IF NOT EXISTS idx_captures_time ON captures(captured_at);

CREATE TABLE IF NOT EXISTS events (
    event_id TEXT PRIMARY KEY,
    occurred_at TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    summary TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'active',
    memory_event_id TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_events_time ON events(occurred_at);
CREATE TABLE IF NOT EXISTS event_sources (
    event_id TEXT NOT NULL REFERENCES events(event_id) ON DELETE CASCADE,
    source_id TEXT NOT NULL REFERENCES captures(source_id) ON DELETE CASCADE,
    role TEXT NOT NULL DEFAULT 'evidence',
    PRIMARY KEY(event_id, source_id)
);
CREATE TABLE IF NOT EXISTS event_people (
    event_id TEXT NOT NULL REFERENCES events(event_id) ON DELETE CASCADE,
    person_id TEXT NOT NULL REFERENCES people(person_id) ON DELETE CASCADE,
    status TEXT NOT NULL DEFAULT 'candidate' CHECK(status IN ('identified','uncertain','unknown','candidate')),
    confidence REAL NOT NULL DEFAULT 0.0,
    source_id TEXT,
    PRIMARY KEY(event_id, person_id)
);
CREATE TABLE IF NOT EXISTS utterances (
    utterance_id TEXT PRIMARY KEY,
    event_id TEXT NOT NULL REFERENCES events(event_id) ON DELETE CASCADE,
    source_id TEXT NOT NULL REFERENCES captures(source_id) ON DELETE CASCADE,
    person_id TEXT REFERENCES people(person_id) ON DELETE SET NULL,
    display_label TEXT NOT NULL DEFAULT '',
    speaker_status TEXT NOT NULL DEFAULT 'unknown',
    text TEXT NOT NULL,
    start_s REAL,
    end_s REAL,
    confidence REAL NOT NULL DEFAULT 0.0
);
CREATE INDEX IF NOT EXISTS idx_utterances_event ON utterances(event_id);

CREATE TABLE IF NOT EXISTS face_sightings (
    sighting_id TEXT PRIMARY KEY,
    source_id TEXT NOT NULL REFERENCES captures(source_id) ON DELETE CASCADE,
    event_id TEXT,
    person_id TEXT REFERENCES people(person_id) ON DELETE SET NULL,
    external_id TEXT,
    status TEXT NOT NULL DEFAULT 'unknown',
    confidence REAL NOT NULL DEFAULT 0.0,
    bbox_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_face_sightings_source ON face_sightings(source_id);

CREATE TABLE IF NOT EXISTS tasks (
    task_id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    action TEXT NOT NULL DEFAULT '',
    responsible_person_id TEXT,
    due_at_utc TEXT,
    due_at_local TEXT,
    timezone TEXT NOT NULL DEFAULT 'Asia/Kolkata',
    recurrence TEXT,
    priority INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL DEFAULT 'needs_scheduling'
        CHECK(status IN ('needs_scheduling','pending','delivered','snoozed','completed','dismissed','missed','cancelled')),
    created_by TEXT NOT NULL CHECK(created_by IN ('auto','family','user')),
    created_by_user TEXT,
    source_event_id TEXT,
    source_utterance_id TEXT,
    source_text TEXT NOT NULL DEFAULT '',
    confidence REAL NOT NULL DEFAULT 0.0,
    medical INTEGER NOT NULL DEFAULT 0,
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    acked_at TEXT,
    ack_kind TEXT,
    snoozed_until TEXT
);
CREATE INDEX IF NOT EXISTS idx_tasks_due ON tasks(status, due_at_utc);
CREATE TABLE IF NOT EXISTS task_deliveries (
    delivery_id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL REFERENCES tasks(task_id) ON DELETE CASCADE,
    due_at TEXT,
    delivered_at TEXT NOT NULL,
    channel TEXT NOT NULL,
    status TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS family_users (
    user_id TEXT PRIMARY KEY,
    username TEXT NOT NULL UNIQUE,
    display_name TEXT NOT NULL DEFAULT '',
    password_hash TEXT NOT NULL,
    salt TEXT NOT NULL,
    role TEXT NOT NULL CHECK(role IN ('admin','family','readonly','patient')),
    person_id TEXT,
    disabled INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS auth_sessions (
    token_hash TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES family_users(user_id) ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    revoked_at TEXT
);
CREATE TABLE IF NOT EXISTS family_sessions (
    session_id TEXT PRIMARY KEY,
    title TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS messages (
    message_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES family_sessions(session_id) ON DELETE CASCADE,
    sender_user_id TEXT,
    role TEXT NOT NULL CHECK(role IN ('patient','family','caregiver','AI','system')),
    text TEXT NOT NULL,
    source_id TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS shares (
    share_id TEXT PRIMARY KEY,
    token_hash TEXT NOT NULL UNIQUE,
    target_type TEXT NOT NULL CHECK(target_type IN ('source','event')),
    target_id TEXT NOT NULL,
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    revoked_at TEXT,
    max_uses INTEGER NOT NULL DEFAULT 10,
    uses INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS jobs (
    job_id TEXT PRIMARY KEY,
    job_type TEXT NOT NULL,
    priority INTEGER NOT NULL,
    payload_json TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'queued'
        CHECK(status IN ('queued','running','paused','completed','failed','cancelled')),
    attempts INTEGER NOT NULL DEFAULT 0,
    max_attempts INTEGER NOT NULL DEFAULT 3,
    checkpoint_json TEXT NOT NULL DEFAULT '{}',
    lease_until TEXT,
    worker TEXT,
    idempotency_key TEXT UNIQUE,
    error TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    started_at TEXT,
    finished_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_jobs_ready ON jobs(status, priority, created_at);

CREATE TABLE IF NOT EXISTS audit (
    audit_id TEXT PRIMARY KEY,
    at TEXT NOT NULL,
    user_id TEXT,
    action TEXT NOT NULL,
    object_type TEXT NOT NULL DEFAULT '',
    object_id TEXT NOT NULL DEFAULT '',
    detail_json TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS questions (
    question_id TEXT PRIMARY KEY,
    user_id TEXT,
    text TEXT NOT NULL,
    normalized TEXT NOT NULL,
    asked_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_questions_norm ON questions(normalized, asked_at);
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE VIRTUAL TABLE IF NOT EXISTS events_fts USING fts5(event_id UNINDEXED, title, summary, tokenize='unicode61');
"""

SCHEMA_V2 = r"""
CREATE TABLE IF NOT EXISTS pairing_sessions (
    session_id TEXT PRIMARY KEY,
    token_hash TEXT NOT NULL UNIQUE,
    claim_hash TEXT,
    user_id TEXT NOT NULL,
    mode TEXT NOT NULL DEFAULT 'lan',
    base_url TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'waiting',
    device_name TEXT NOT NULL DEFAULT '',
    platform TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    detected_at TEXT,
    approved_at TEXT,
    claimed_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_pairing_status ON pairing_sessions(status, expires_at);
CREATE TABLE IF NOT EXISTS paired_devices (
    device_id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    name TEXT NOT NULL DEFAULT '',
    platform TEXT NOT NULL DEFAULT '',
    token_hash TEXT NOT NULL UNIQUE,
    session_id TEXT,
    mode TEXT NOT NULL DEFAULT 'lan',
    created_at TEXT NOT NULL,
    last_seen TEXT,
    last_upload TEXT,
    revoked_at TEXT
);
"""

SCHEMA_V3 = r"""
CREATE TABLE IF NOT EXISTS chat_sessions (
    session_id TEXT PRIMARY KEY,
    user_id TEXT,
    title TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS chat_messages (
    message_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES chat_sessions(session_id) ON DELETE CASCADE,
    role TEXT NOT NULL CHECK(role IN ('user','assistant')),
    text TEXT NOT NULL,
    citations_json TEXT NOT NULL DEFAULT '[]',
    llm_model TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_chat_messages_session ON chat_messages(session_id, created_at);
"""
SCHEMA_V4 = r"""
-- conversations gain a summary/model and tool-aware messages
ALTER TABLE chat_sessions ADD COLUMN summary TEXT NOT NULL DEFAULT '';
ALTER TABLE chat_sessions ADD COLUMN model TEXT NOT NULL DEFAULT '';
ALTER TABLE chat_sessions ADD COLUMN status TEXT NOT NULL DEFAULT 'active';

-- chat_messages: allow tool rows and keep tool calls/results
CREATE TABLE IF NOT EXISTS chat_messages_v4 (
    message_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES chat_sessions(session_id) ON DELETE CASCADE,
    role TEXT NOT NULL CHECK(role IN ('user','assistant','tool')),
    text TEXT NOT NULL,
    citations_json TEXT NOT NULL DEFAULT '[]',
    tool_calls_json TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL DEFAULT 'done',
    llm_model TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
INSERT INTO chat_messages_v4(message_id, session_id, role, text, citations_json, tool_calls_json, status,
                             llm_model, created_at)
SELECT message_id, session_id, role, text, citations_json, '[]', 'done', llm_model, created_at
FROM chat_messages;
DROP TABLE chat_messages;
ALTER TABLE chat_messages_v4 RENAME TO chat_messages;
CREATE INDEX IF NOT EXISTS idx_chat_messages_session ON chat_messages(session_id, created_at);

-- an unfinished action the assistant is waiting to complete (missing time etc.)
CREATE TABLE IF NOT EXISTS chat_pending (
    session_id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    payload_json TEXT NOT NULL DEFAULT '{}',
    question TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

-- reminders: description and all-day support
ALTER TABLE tasks ADD COLUMN description TEXT NOT NULL DEFAULT '';
ALTER TABLE tasks ADD COLUMN all_day INTEGER NOT NULL DEFAULT 0;
"""




SCHEMA_V5 = r"""
-- personal invitation links for new family accounts
CREATE TABLE IF NOT EXISTS invites (
    invite_id TEXT PRIMARY KEY,
    token TEXT NOT NULL UNIQUE,
    label TEXT NOT NULL DEFAULT '',
    role TEXT NOT NULL DEFAULT 'family',
    person_id TEXT,
    created_by TEXT,
    created_at TEXT NOT NULL,
    expires_at TEXT,
    revoked_at TEXT,
    used_at TEXT,
    used_by TEXT
);
CREATE INDEX IF NOT EXISTS idx_invites_token ON invites(token);
"""

SCHEMA_V6 = r"""
-- overnight processing: a job can wait for its window before it runs
ALTER TABLE jobs ADD COLUMN run_after TEXT;
CREATE INDEX IF NOT EXISTS idx_jobs_run_after ON jobs(status, run_after);
"""

SCHEMA_V7 = r"""
-- voice review: keep the diarization speaker key so a label can be corrected per voice cluster
ALTER TABLE utterances ADD COLUMN speaker_key TEXT NOT NULL DEFAULT '';
CREATE INDEX IF NOT EXISTS idx_utterances_speaker ON utterances(source_id, speaker_key);
-- every human correction is recorded so it survives restarts and can be audited
CREATE TABLE IF NOT EXISTS speaker_corrections (
    correction_id TEXT PRIMARY KEY,
    source_id TEXT NOT NULL,
    speaker_key TEXT NOT NULL,
    person_id TEXT,
    name TEXT NOT NULL,
    old_label TEXT NOT NULL DEFAULT '',
    corrected_by TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_speaker_corrections ON speaker_corrections(source_id, speaker_key);
"""


class Store:
    """Thread-safe SQLite access with short transactions."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.conn = sqlite3.connect(str(self.path), check_same_thread=False, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA busy_timeout=5000")
        self.migrate()

    def migrate(self) -> None:
        with self._lock:
            self.conn.executescript(SCHEMA_V1)
            row = self.conn.execute("SELECT MAX(version) AS v FROM schema_migrations").fetchone()
            if not row or row["v"] is None:
                self.conn.execute(
                    "INSERT INTO schema_migrations(version, applied_at) VALUES (1, ?)", (iso(utc_now()),)
                )
                row = self.conn.execute("SELECT MAX(version) AS v FROM schema_migrations").fetchone()
            if (row["v"] or 0) < 2:
                self.conn.executescript(SCHEMA_V2)
                self.conn.execute(
                    "INSERT INTO schema_migrations(version, applied_at) VALUES (2, ?)", (iso(utc_now()),)
                )
            if (row["v"] or 0) < 3:
                self.conn.executescript(SCHEMA_V3)
                self.conn.execute(
                    "INSERT INTO schema_migrations(version, applied_at) VALUES (3, ?)", (iso(utc_now()),)
                )
            if (row["v"] or 0) < 4:
                self.conn.executescript(SCHEMA_V4)
                self.conn.execute(
                    "INSERT INTO schema_migrations(version, applied_at) VALUES (4, ?)", (iso(utc_now()),)
                )
            if (row["v"] or 0) < 5:
                self.conn.executescript(SCHEMA_V5)
                self.conn.execute(
                    "INSERT INTO schema_migrations(version, applied_at) VALUES (5, ?)", (iso(utc_now()),)
                )
            if (row["v"] or 0) < 6:
                self.conn.executescript(SCHEMA_V6)
                self.conn.execute(
                    "INSERT INTO schema_migrations(version, applied_at) VALUES (6, ?)", (iso(utc_now()),)
                )
            if (row["v"] or 0) < 7:
                self.conn.executescript(SCHEMA_V7)
                self.conn.execute(
                    "INSERT INTO schema_migrations(version, applied_at) VALUES (7, ?)", (iso(utc_now()),)
                )

    def close(self) -> None:
        with self._lock:
            self.conn.close()

    # -- generic helpers -------------------------------------------------
    def execute(self, sql: str, params: Iterable[Any] = ()) -> sqlite3.Cursor:
        with self._lock:
            return self.conn.execute(sql, tuple(params))

    def query(self, sql: str, params: Iterable[Any] = ()) -> list[sqlite3.Row]:
        with self._lock:
            return list(self.conn.execute(sql, tuple(params)).fetchall())

    def one(self, sql: str, params: Iterable[Any] = ()) -> sqlite3.Row | None:
        with self._lock:
            return self.conn.execute(sql, tuple(params)).fetchone()

    def transaction(self):
        return _Transaction(self)

    def audit(self, action: str, *, user_id: str | None = None, object_type: str = "",
              object_id: str = "", detail: dict | None = None) -> None:
        from .ids import new_id
        self.execute(
            "INSERT INTO audit(audit_id, at, user_id, action, object_type, object_id, detail_json)"
            " VALUES (?,?,?,?,?,?,?)",
            (new_id("audit"), iso(utc_now()), user_id, action, object_type, object_id,
             json.dumps(detail or {}, ensure_ascii=False)),
        )

    def setting(self, key: str, default: str | None = None) -> str | None:
        row = self.one("SELECT value FROM settings WHERE key=?", (key,))
        return row["value"] if row else default

    def set_setting(self, key: str, value: str) -> None:
        self.execute(
            "INSERT INTO settings(key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, value),
        )


class _Transaction:
    def __init__(self, store: Store):
        self.store = store

    def __enter__(self):
        self.store._lock.acquire()
        self.store.conn.execute("BEGIN IMMEDIATE")
        return self.store.conn

    def __exit__(self, exc_type, exc, tb):
        try:
            if exc_type is None:
                self.store.conn.execute("COMMIT")
            else:
                self.store.conn.execute("ROLLBACK")
        finally:
            self.store._lock.release()
        return False
