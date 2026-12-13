"""Semantic memory index backed by the Liquid embedding model.

Vectors are stored in SQLite (same database as the memories) so the index is
part of the persistent memory architecture, not the model's context window.
"""
from __future__ import annotations

import json
import math
import sqlite3
from array import array

SCHEMA = """
CREATE TABLE IF NOT EXISTS memory_embeddings (
    event_id TEXT NOT NULL,
    model TEXT NOT NULL,
    dim INTEGER NOT NULL,
    text TEXT NOT NULL,
    vector BLOB NOT NULL,
    updated_at TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (event_id, model)
);
CREATE INDEX IF NOT EXISTS idx_memory_embeddings_model ON memory_embeddings(model);
"""


def ensure_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    conn.commit()


def _to_blob(vec: list[float]) -> bytes:
    return array("f", vec).tobytes()


def _from_blob(blob: bytes) -> list[float]:
    a = array("f")
    a.frombytes(blob)
    return list(a)


def index_events(conn: sqlite3.Connection, manager, rows: list[tuple[str, str]],
                 model: str = "LiquidAI/LFM2.5-Embedding-350M") -> int:
    """rows: [(event_id, text)]. Embeds with the real model and upserts vectors."""
    ensure_schema(conn)
    if not rows:
        return 0
    vectors = manager.embed([text for _, text in rows])
    for (event_id, text), vec in zip(rows, vectors):
        conn.execute(
            "INSERT INTO memory_embeddings(event_id, model, dim, text, vector, updated_at) "
            "VALUES (?,?,?,?,?,datetime('now')) "
            "ON CONFLICT(event_id, model) DO UPDATE SET dim=excluded.dim, text=excluded.text, "
            "vector=excluded.vector, updated_at=datetime('now')",
            (event_id, model, len(vec), text[:4000], _to_blob(vec)))
    conn.commit()
    return len(rows)


def search(conn: sqlite3.Connection, manager, query: str, k: int = 5,
           model: str = "LiquidAI/LFM2.5-Embedding-350M") -> list[dict]:
    ensure_schema(conn)
    qv = manager.embed([query])[0]
    rows = list(conn.execute(
        "SELECT event_id, text, vector FROM memory_embeddings WHERE model=?", (model,)))
    scored = []
    for event_id, text, blob in rows:
        vec = _from_blob(blob)
        dot = sum(a * b for a, b in zip(qv, vec))
        na = math.sqrt(sum(a * a for a in qv))
        nb = math.sqrt(sum(b * b for b in vec))
        scored.append((dot / (na * nb) if na and nb else 0.0, event_id, text))
    scored.sort(reverse=True)
    return [{"event_id": e, "score": round(s, 4), "text": t} for s, e, t in scored[:k]]
