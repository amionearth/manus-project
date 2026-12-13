from __future__ import annotations

import sqlite3
from pathlib import Path

SCHEMA = r"""
PRAGMA foreign_keys = ON;
CREATE TABLE IF NOT EXISTS raw_items (
    source_id TEXT PRIMARY KEY,
    modality TEXT NOT NULL,
    file_path TEXT,
    raw_text TEXT,
    captured_at TEXT NOT NULL,
    event_time TEXT,
    checksum TEXT,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS events (
    event_id TEXT PRIMARY KEY,
    event_time TEXT,
    capture_start TEXT NOT NULL,
    capture_end TEXT NOT NULL,
    summary TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS event_sources (
    event_id TEXT NOT NULL REFERENCES events(event_id) ON DELETE CASCADE,
    source_id TEXT NOT NULL REFERENCES raw_items(source_id) ON DELETE CASCADE,
    PRIMARY KEY (event_id, source_id)
);
CREATE TABLE IF NOT EXISTS entities (
    entity_id TEXT PRIMARY KEY,
    entity_type TEXT NOT NULL CHECK(entity_type IN ('person','object','place','organization','unknown')),
    canonical_name TEXT NOT NULL,
    confidence REAL NOT NULL DEFAULT 1.0 CHECK(confidence >= 0 AND confidence <= 1),
    identity_status TEXT NOT NULL DEFAULT 'identified' CHECK(identity_status IN ('identified','uncertain','unknown')),
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS aliases (
    alias_id INTEGER PRIMARY KEY AUTOINCREMENT,
    entity_id TEXT NOT NULL REFERENCES entities(entity_id) ON DELETE CASCADE,
    alias_norm TEXT NOT NULL,
    alias_text TEXT NOT NULL,
    confidence REAL NOT NULL DEFAULT 1.0 CHECK(confidence >= 0 AND confidence <= 1),
    UNIQUE(entity_id, alias_norm)
);
CREATE INDEX IF NOT EXISTS idx_aliases_norm ON aliases(alias_norm);
CREATE TABLE IF NOT EXISTS event_people (
    event_id TEXT NOT NULL REFERENCES events(event_id) ON DELETE CASCADE,
    person_id TEXT NOT NULL REFERENCES entities(entity_id) ON DELETE CASCADE,
    status TEXT NOT NULL CHECK(status IN ('identified','uncertain','unknown')),
    confidence REAL NOT NULL DEFAULT 1.0 CHECK(confidence >= 0 AND confidence <= 1),
    PRIMARY KEY(event_id, person_id)
);
CREATE TABLE IF NOT EXISTS utterances (
    utterance_id TEXT PRIMARY KEY,
    event_id TEXT NOT NULL REFERENCES events(event_id) ON DELETE CASCADE,
    source_id TEXT NOT NULL REFERENCES raw_items(source_id) ON DELETE CASCADE,
    person_id TEXT REFERENCES entities(entity_id) ON DELETE SET NULL,
    display_label TEXT NOT NULL,
    speaker_status TEXT NOT NULL CHECK(speaker_status IN ('identified','uncertain','unknown')),
    text TEXT NOT NULL,
    start_seconds REAL,
    end_seconds REAL,
    utterance_time TEXT NOT NULL,
    confidence REAL NOT NULL DEFAULT 1.0 CHECK(confidence >= 0 AND confidence <= 1)
);
CREATE INDEX IF NOT EXISTS idx_utterances_event_time ON utterances(event_id, utterance_time);
CREATE TABLE IF NOT EXISTS assertions (
    assertion_id TEXT PRIMARY KEY,
    event_id TEXT NOT NULL REFERENCES events(event_id) ON DELETE CASCADE,
    source_id TEXT NOT NULL REFERENCES raw_items(source_id) ON DELETE CASCADE,
    source_utterance_id TEXT REFERENCES utterances(utterance_id) ON DELETE SET NULL,
    subject_entity_id TEXT REFERENCES entities(entity_id) ON DELETE SET NULL,
    subject_text TEXT,
    action TEXT NOT NULL,
    object_entity_id TEXT REFERENCES entities(entity_id) ON DELETE SET NULL,
    object_text TEXT,
    assertion_time TEXT,
    kind TEXT NOT NULL CHECK(kind IN ('observed','said','inferred')),
    confidence REAL NOT NULL CHECK(confidence >= 0 AND confidence <= 1),
    claim_text TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_assertions_event ON assertions(event_id);
CREATE INDEX IF NOT EXISTS idx_assertions_time ON assertions(assertion_time);
CREATE TABLE IF NOT EXISTS keywords (
    keyword_id INTEGER PRIMARY KEY AUTOINCREMENT,
    canonical TEXT NOT NULL UNIQUE,
    normalized TEXT NOT NULL UNIQUE
);
CREATE TABLE IF NOT EXISTS event_keywords (
    event_id TEXT NOT NULL REFERENCES events(event_id) ON DELETE CASCADE,
    keyword_id INTEGER NOT NULL REFERENCES keywords(keyword_id) ON DELETE CASCADE,
    role TEXT NOT NULL CHECK(role IN ('person','action','object','place')),
    entity_id TEXT REFERENCES entities(entity_id) ON DELETE SET NULL,
    PRIMARY KEY(event_id, keyword_id, role)
);
CREATE TABLE IF NOT EXISTS topics (
    topic_id INTEGER PRIMARY KEY AUTOINCREMENT,
    domain TEXT NOT NULL,
    label TEXT NOT NULL,
    parent_topic_id INTEGER REFERENCES topics(topic_id) ON DELETE SET NULL,
    UNIQUE(domain, label, parent_topic_id)
);
CREATE TABLE IF NOT EXISTS topic_keywords (
    topic_id INTEGER NOT NULL REFERENCES topics(topic_id) ON DELETE CASCADE,
    keyword_id INTEGER NOT NULL REFERENCES keywords(keyword_id) ON DELETE CASCADE,
    PRIMARY KEY(topic_id, keyword_id)
);
CREATE TABLE IF NOT EXISTS event_topics (
    event_id TEXT NOT NULL REFERENCES events(event_id) ON DELETE CASCADE,
    topic_id INTEGER NOT NULL REFERENCES topics(topic_id) ON DELETE CASCADE,
    PRIMARY KEY(event_id, topic_id)
);
CREATE TABLE IF NOT EXISTS states (
    state_id TEXT PRIMARY KEY,
    entity_id TEXT NOT NULL REFERENCES entities(entity_id) ON DELETE CASCADE,
    attribute TEXT NOT NULL,
    value TEXT NOT NULL,
    valid_from TEXT NOT NULL,
    valid_to TEXT,
    source_event TEXT NOT NULL REFERENCES events(event_id) ON DELETE CASCADE,
    source_id TEXT REFERENCES raw_items(source_id) ON DELETE CASCADE,
    kind TEXT NOT NULL CHECK(kind IN ('observed','said','inferred')),
    confidence REAL NOT NULL CHECK(confidence >= 0 AND confidence <= 1)
);
CREATE INDEX IF NOT EXISTS idx_states_entity_attr_time ON states(entity_id, attribute, valid_from);
CREATE TABLE IF NOT EXISTS links (
    link_id TEXT PRIMARY KEY,
    from_event TEXT NOT NULL REFERENCES events(event_id) ON DELETE CASCADE,
    to_event TEXT NOT NULL REFERENCES events(event_id) ON DELETE CASCADE,
    relation TEXT NOT NULL CHECK(relation IN ('same_person','same_object','follow_up','repeats','state_change','related_topic')),
    confidence REAL NOT NULL CHECK(confidence >= 0 AND confidence <= 1),
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(from_event,to_event,relation)
);
CREATE TABLE IF NOT EXISTS commitments (
    commitment_id TEXT PRIMARY KEY,
    event_id TEXT NOT NULL REFERENCES events(event_id) ON DELETE CASCADE,
    source_id TEXT NOT NULL REFERENCES raw_items(source_id) ON DELETE CASCADE,
    text TEXT NOT NULL,
    responsible_entity_id TEXT REFERENCES entities(entity_id) ON DELETE SET NULL,
    due_at TEXT,
    status TEXT NOT NULL DEFAULT 'open',
    kind TEXT NOT NULL CHECK(kind IN ('observed','said','inferred'))
);
CREATE TABLE IF NOT EXISTS vectors (
    event_id TEXT PRIMARY KEY REFERENCES events(event_id) ON DELETE CASCADE,
    model_key TEXT NOT NULL,
    dimensions INTEGER NOT NULL,
    vector BLOB NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS jobs (
    job_id TEXT PRIMARY KEY,
    job_type TEXT NOT NULL,
    source_id TEXT REFERENCES raw_items(source_id) ON DELETE CASCADE,
    priority INTEGER NOT NULL,
    payload_json TEXT NOT NULL,
    step INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'queued' CHECK(status IN ('queued','running','done','cancelled','error')),
    attempts INTEGER NOT NULL DEFAULT 0,
    error TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_jobs_ready ON jobs(status, priority, created_at);
CREATE VIRTUAL TABLE IF NOT EXISTS events_fts USING fts5(event_id UNINDEXED, summary, tokenize='unicode61');
CREATE VIRTUAL TABLE IF NOT EXISTS utterances_fts USING fts5(utterance_id UNINDEXED, event_id UNINDEXED, text, tokenize='unicode61');
"""


def connect(path: str | Path) -> sqlite3.Connection:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(p), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    return conn


def initialize(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    columns = {row[1] for row in conn.execute("PRAGMA table_info(states)")}
    if "source_id" not in columns:
        conn.execute("ALTER TABLE states ADD COLUMN source_id TEXT REFERENCES raw_items(source_id) ON DELETE CASCADE")
    conn.commit()
