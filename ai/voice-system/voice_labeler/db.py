"""SQLite storage for voice_labeler.

Tables
------
persons      one row per known person OR per persistent unknown voice.
voiceprints  one row per stored embedding (several per person is allowed).
meta         small key/value store (e.g. the unknown voice counter).

Embeddings are stored as float32 blobs and are always L2-normalised on the way
in, so cosine similarity is a plain dot product on read.
"""
from __future__ import annotations

import sqlite3
import threading
import uuid
import re
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Iterator

import numpy as np

SCHEMA = """
CREATE TABLE IF NOT EXISTS persons (
    person_id     TEXT PRIMARY KEY,
    name          TEXT NOT NULL DEFAULT '',
    relation      TEXT NOT NULL DEFAULT '',
    kind          TEXT NOT NULL CHECK (kind IN ('known', 'unknown')),
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS voiceprints (
    print_id      TEXT PRIMARY KEY,
    person_id     TEXT NOT NULL REFERENCES persons(person_id) ON DELETE CASCADE,
    embedding     BLOB NOT NULL,
    dim           INTEGER NOT NULL,
    source        TEXT NOT NULL DEFAULT '',
    quality       REAL,
    created_at    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_voiceprints_person ON voiceprints(person_id);

CREATE TABLE IF NOT EXISTS meta (
    key           TEXT PRIMARY KEY,
    value         TEXT NOT NULL
);
"""


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def pack_embedding(vec: np.ndarray) -> bytes:
    v = np.asarray(vec, dtype=np.float32).ravel()
    n = float(np.linalg.norm(v))
    if n > 0:
        v = v / n
    return v.astype(np.float32).tobytes()


def unpack_embedding(blob: bytes) -> np.ndarray:
    return np.frombuffer(blob, dtype=np.float32).copy()


def normalize(vec: np.ndarray) -> np.ndarray:
    v = np.asarray(vec, dtype=np.float32).ravel()
    n = float(np.linalg.norm(v))
    return v / n if n > 0 else v


def slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", (text or "").lower()).strip("_")
    return slug or uuid.uuid4().hex[:6]


class VoiceStore:
    def __init__(self, db_path: str | Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        with self._conn() as conn:
            conn.executescript(SCHEMA)

    @contextmanager
    def _conn(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            conn = sqlite3.connect(self.db_path, timeout=30)
            conn.execute("PRAGMA foreign_keys = ON")
            try:
                yield conn
                conn.commit()
            finally:
                conn.close()

    # ------------------------------------------------------------------ persons
    def add_person(self, name: str, relation: str, kind: str = "known", person_id: str | None = None) -> str:
        """Create a person. person_id defaults to p_<slug> with a numeric suffix on collision."""
        base = person_id or f"p_{slugify(name)}"
        person_id = base
        now = utcnow()
        with self._conn() as conn:
            suffix = 2
            while conn.execute("SELECT 1 FROM persons WHERE person_id = ?", (person_id,)).fetchone():
                person_id = f"{base}_{suffix}"
                suffix += 1
            conn.execute(
                "INSERT INTO persons(person_id, name, relation, kind, created_at, updated_at)"
                " VALUES (?,?,?,?,?,?)",
                (person_id, name, relation, kind, now, now),
            )
        return person_id

    def get_person(self, person_id: str) -> dict | None:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT person_id, name, relation, kind, created_at, updated_at"
                " FROM persons WHERE person_id = ?",
                (person_id,),
            ).fetchone()
        if not row:
            return None
        return {
            "person_id": row[0],
            "name": row[1],
            "relation": row[2],
            "kind": row[3],
            "created_at": row[4],
            "updated_at": row[5],
        }

    def find_person_by_name(self, name: str) -> dict | None:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT person_id FROM persons WHERE lower(name) = lower(?) AND kind = 'known'",
                (name,),
            ).fetchone()
        return self.get_person(row[0]) if row else None

    def rename_person(self, person_id: str, name: str, relation: str) -> None:
        with self._conn() as conn:
            conn.execute(
                "UPDATE persons SET name = ?, relation = ?, kind = 'known', updated_at = ?"
                " WHERE person_id = ?",
                (name, relation, utcnow(), person_id),
            )

    def delete_person(self, person_id: str) -> bool:
        """Delete a person and every voiceprint; VACUUM scrubs the freed pages."""
        deleted = False
        with self._conn() as conn:
            conn.execute("DELETE FROM voiceprints WHERE person_id = ?", (person_id,))
            cur = conn.execute("DELETE FROM persons WHERE person_id = ?", (person_id,))
            deleted = cur.rowcount > 0
        if deleted:
            # VACUUM cannot run inside a transaction, so use its own connection
            with self._lock:
                vacuum = sqlite3.connect(self.db_path, isolation_level=None, timeout=30)
                try:
                    vacuum.execute("VACUUM")
                finally:
                    vacuum.close()
        return deleted

    def list_persons(self) -> list[dict]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT p.person_id, p.name, p.relation, p.kind, p.created_at,"
                "       COUNT(v.print_id)"
                "  FROM persons p LEFT JOIN voiceprints v ON v.person_id = p.person_id"
                " GROUP BY p.person_id ORDER BY p.kind, p.name"
            ).fetchall()
        return [
            {
                "person_id": r[0],
                "name": r[1],
                "relation": r[2],
                "kind": r[3],
                "created_at": r[4],
                "n_voiceprints": r[5],
            }
            for r in rows
        ]

    # -------------------------------------------------------------- voiceprints
    def add_voiceprint(
        self,
        person_id: str,
        embedding: np.ndarray,
        source: str = "",
        quality: float | None = None,
    ) -> str:
        print_id = f"vp_{uuid.uuid4().hex[:8]}"
        emb = np.asarray(embedding, dtype=np.float32).ravel()
        with self._conn() as conn:
            conn.execute(
                "INSERT INTO voiceprints(print_id, person_id, embedding, dim, source, quality, created_at)"
                " VALUES (?,?,?,?,?,?,?)",
                (print_id, person_id, pack_embedding(emb), emb.size, source, quality, utcnow()),
            )
            conn.execute(
                "UPDATE persons SET updated_at = ? WHERE person_id = ?", (utcnow(), person_id)
            )
        return print_id

    def voiceprints(self, person_id: str | None = None) -> list[dict]:
        sql = "SELECT print_id, person_id, embedding, dim, source, quality, created_at FROM voiceprints"
        params: tuple = ()
        if person_id:
            sql += " WHERE person_id = ?"
            params = (person_id,)
        with self._conn() as conn:
            rows = conn.execute(sql + " ORDER BY created_at", params).fetchall()
        return [
            {
                "print_id": r[0],
                "person_id": r[1],
                "embedding": unpack_embedding(r[2]),
                "dim": r[3],
                "source": r[4],
                "quality": r[5],
                "created_at": r[6],
            }
            for r in rows
        ]

    def count_voiceprints(self, person_id: str) -> int:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT COUNT(*) FROM voiceprints WHERE person_id = ?", (person_id,)
            ).fetchone()
        return int(row[0])

    def centroids(self) -> dict[str, np.ndarray]:
        """Mean of all voiceprints per person, L2-normalised."""
        grouped: dict[str, list[np.ndarray]] = {}
        for vp in self.voiceprints():
            grouped.setdefault(vp["person_id"], []).append(vp["embedding"])
        return {pid: normalize(np.mean(np.stack(v), axis=0)) for pid, v in grouped.items()}

    # -------------------------------------------------------------------- meta
    def next_unknown_index(self) -> int:
        with self._conn() as conn:
            row = conn.execute("SELECT value FROM meta WHERE key = 'unknown_counter'").fetchone()
            nxt = int(row[0]) + 1 if row else 1
            conn.execute(
                "INSERT INTO meta(key, value) VALUES('unknown_counter', ?)"
                " ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (str(nxt),),
            )
        return nxt

    def unknown_index(self) -> int:
        with self._conn() as conn:
            row = conn.execute("SELECT value FROM meta WHERE key = 'unknown_counter'").fetchone()
        return int(row[0]) if row else 0


def merge_embeddings(vectors: Iterable[np.ndarray], weights: Iterable[float] | None = None) -> np.ndarray:
    """Duration-weighted mean of several embeddings (already normalised on input)."""
    vecs = [np.asarray(v, dtype=np.float32).ravel() for v in vectors]
    if not vecs:
        raise ValueError("no embeddings to merge")
    w = np.asarray(list(weights) if weights is not None else np.ones(len(vecs)), dtype=np.float32)
    if w.sum() <= 0:
        w = np.ones(len(vecs), dtype=np.float32)
    w = w / w.sum()
    return normalize(np.sum(np.stack([v * wi for v, wi in zip(vecs, w)]), axis=0))
