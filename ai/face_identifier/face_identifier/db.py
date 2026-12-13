from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable
import json
import logging
import sqlite3
import uuid

import numpy as np

log = logging.getLogger(__name__)


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def normalize_embedding(value: np.ndarray | Iterable[float]) -> np.ndarray:
    vector = np.asarray(value, dtype=np.float32).reshape(-1)
    norm = float(np.linalg.norm(vector))
    if not np.isfinite(norm) or norm < 1e-12:
        raise ValueError("Embedding is empty, non-finite, or has zero norm")
    return vector / norm


def pack_embedding(value: np.ndarray | Iterable[float]) -> bytes:
    return normalize_embedding(value).astype("<f4", copy=False).tobytes()


def unpack_embedding(value: bytes) -> np.ndarray:
    return normalize_embedding(np.frombuffer(value, dtype="<f4").copy())


class FaceMemoryDB:
    """Small SQLite-backed gallery. Every vector is stored L2-normalized."""

    SCHEMA_VERSION = 1

    def __init__(self, path: str | Path, gallery_cap: int = 20):
        self.path = Path(path).expanduser().resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.gallery_cap = max(1, int(gallery_cap))
        self.conn = sqlite3.connect(str(self.path), timeout=30, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA busy_timeout=30000")
        self.initialize()

    def close(self) -> None:
        self.conn.close()

    def initialize(self) -> None:
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS metadata (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS people (
                person_id TEXT PRIMARY KEY,
                kind TEXT NOT NULL DEFAULT 'person' CHECK(kind IN ('person','unknown')),
                name TEXT NOT NULL,
                relation TEXT NOT NULL DEFAULT '',
                notes TEXT NOT NULL DEFAULT '',
                first_seen TEXT,
                last_seen TEXT,
                times_seen INTEGER NOT NULL DEFAULT 0,
                linked_voice_person_id TEXT,
                created_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_people_kind ON people(kind);
            CREATE TABLE IF NOT EXISTS embeddings (
                embedding_id INTEGER PRIMARY KEY AUTOINCREMENT,
                person_id TEXT NOT NULL REFERENCES people(person_id) ON DELETE CASCADE,
                vector BLOB NOT NULL,
                created_at TEXT NOT NULL,
                quality_score REAL,
                snapshot_path TEXT,
                source_file TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_embeddings_person ON embeddings(person_id, created_at);
            CREATE TABLE IF NOT EXISTS sightings (
                sighting_id INTEGER PRIMARY KEY AUTOINCREMENT,
                person_id TEXT REFERENCES people(person_id) ON DELETE SET NULL,
                pending_key TEXT,
                observed_at TEXT NOT NULL,
                source_file TEXT,
                bbox_json TEXT NOT NULL,
                score REAL,
                snapshot_path TEXT,
                embedding_id INTEGER REFERENCES embeddings(embedding_id) ON DELETE SET NULL,
                status TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_sightings_person_time ON sightings(person_id, observed_at);
            CREATE TABLE IF NOT EXISTS pending_unknowns (
                pending_key TEXT PRIMARY KEY,
                vector BLOB NOT NULL,
                sightings INTEGER NOT NULL,
                first_seen TEXT NOT NULL,
                last_seen TEXT NOT NULL,
                snapshot_path TEXT
            );
            """
        )
        self.conn.execute("INSERT OR REPLACE INTO metadata(key,value) VALUES('schema_version',?)", (str(self.SCHEMA_VERSION),))
        self.conn.commit()

    def create_person(
        self,
        name: str,
        relation: str = "",
        notes: str = "",
        kind: str = "person",
        person_id: str | None = None,
        created_at: str | None = None,
    ) -> str:
        if kind not in {"person", "unknown"}:
            raise ValueError("kind must be 'person' or 'unknown'")
        pid = person_id or ("p_" + uuid.uuid4().hex[:10])
        stamp = created_at or now_iso()
        self.conn.execute(
            "INSERT INTO people(person_id,kind,name,relation,notes,created_at) VALUES(?,?,?,?,?,?)",
            (pid, kind, name.strip(), relation.strip(), notes.strip(), stamp),
        )
        self.conn.commit()
        return pid

    def get_person(self, person_id: str) -> dict[str, Any] | None:
        row = self.conn.execute("SELECT * FROM people WHERE person_id=?", (person_id,)).fetchone()
        return dict(row) if row else None

    def list_people(self, include_unknown: bool = True) -> list[dict[str, Any]]:
        where = "" if include_unknown else "WHERE kind='person'"
        return [dict(row) for row in self.conn.execute(f"SELECT * FROM people {where} ORDER BY kind,name COLLATE NOCASE")]

    def add_embedding(
        self,
        person_id: str,
        vector: np.ndarray | Iterable[float],
        quality_score: float | None = None,
        snapshot_path: str | None = None,
        source_file: str | None = None,
        created_at: str | None = None,
    ) -> int:
        if not self.get_person(person_id):
            raise KeyError(f"Unknown person_id: {person_id}")
        blob = pack_embedding(vector)
        stamp = created_at or now_iso()
        cursor = self.conn.execute(
            "INSERT INTO embeddings(person_id,vector,created_at,quality_score,snapshot_path,source_file) VALUES(?,?,?,?,?,?)",
            (person_id, blob, stamp, quality_score, snapshot_path, source_file),
        )
        # Keep the freshest samples; sighting references are safely nulled by FK.
        stale = self.conn.execute(
            "SELECT embedding_id FROM embeddings WHERE person_id=? ORDER BY created_at DESC,embedding_id DESC LIMIT -1 OFFSET ?",
            (person_id, self.gallery_cap),
        ).fetchall()
        if stale:
            self.conn.executemany("DELETE FROM embeddings WHERE embedding_id=?", [(r[0],) for r in stale])
        self.conn.commit()
        return int(cursor.lastrowid)

    def gallery(self, include_unknown: bool = False) -> list[dict[str, Any]]:
        clauses = []
        if not include_unknown:
            clauses.append("p.kind='person'")
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        rows = self.conn.execute(
            "SELECT e.*,p.kind,p.name,p.relation,p.notes,p.last_seen,p.times_seen,p.first_seen,p.linked_voice_person_id "
            "FROM embeddings e JOIN people p ON p.person_id=e.person_id" + where
        ).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["vector"] = unpack_embedding(item["vector"])
            result.append(item)
        return result

    def add_sighting(
        self,
        person_id: str | None,
        observed_at: str,
        source_file: str | None,
        bbox: list[float],
        score: float | None,
        snapshot_path: str | None,
        embedding_id: int | None,
        status: str,
        pending_key: str | None = None,
    ) -> int:
        cur = self.conn.execute(
            "INSERT INTO sightings(person_id,pending_key,observed_at,source_file,bbox_json,score,snapshot_path,embedding_id,status) VALUES(?,?,?,?,?,?,?,?,?)",
            (person_id, pending_key, observed_at, source_file, json.dumps([float(x) for x in bbox]), score, snapshot_path, embedding_id, status),
        )
        if person_id:
            self.conn.execute(
                "UPDATE people SET first_seen=CASE WHEN first_seen IS NULL OR first_seen>? THEN ? ELSE first_seen END, "
                "last_seen=CASE WHEN last_seen IS NULL OR last_seen<? THEN ? ELSE last_seen END, times_seen=times_seen+1 WHERE person_id=?",
                (observed_at, observed_at, observed_at, observed_at, person_id),
            )
        self.conn.commit()
        return int(cur.lastrowid)

    def observe_unknown(
        self,
        vector: np.ndarray,
        threshold: float,
        min_sightings: int,
        snapshot_path: str | None = None,
    ) -> tuple[str | None, str | None]:
        """Return (persistent unknown id, pending key); never create on one sighting."""
        query = normalize_embedding(vector)
        unknown_gallery = self.gallery(include_unknown=True)
        unknown_gallery = [item for item in unknown_gallery if item["kind"] == "unknown"]
        best_id, best_score = None, -1.0
        for item in unknown_gallery:
            score = float(np.dot(query, item["vector"]))
            if score > best_score:
                best_id, best_score = item["person_id"], score
        if best_id is not None and best_score >= threshold:
            self.add_embedding(best_id, query, snapshot_path=snapshot_path)
            return best_id, None

        rows = self.conn.execute("SELECT * FROM pending_unknowns ORDER BY first_seen").fetchall()
        pending_match = None
        for row in rows:
            score = float(np.dot(query, unpack_embedding(row["vector"])))
            if score >= threshold:
                pending_match = row
                break
        stamp = now_iso()
        if pending_match is None:
            key = uuid.uuid4().hex
            self.conn.execute(
                "INSERT INTO pending_unknowns(pending_key,vector,sightings,first_seen,last_seen,snapshot_path) VALUES(?,?,?,?,?,?)",
                (key, pack_embedding(query), 1, stamp, stamp, snapshot_path),
            )
            self.conn.commit()
            return None, key

        key = pending_match["pending_key"]
        count = int(pending_match["sightings"]) + 1
        avg = normalize_embedding(unpack_embedding(pending_match["vector"]) * (count - 1) + query)
        self.conn.execute(
            "UPDATE pending_unknowns SET vector=?,sightings=?,last_seen=?,snapshot_path=COALESCE(snapshot_path,?) WHERE pending_key=?",
            (pack_embedding(avg), count, stamp, snapshot_path, key),
        )
        if count < max(2, min_sightings):
            self.conn.commit()
            return None, key

        number = int(self.conn.execute("SELECT COUNT(*) FROM people WHERE kind='unknown'").fetchone()[0]) + 1
        unknown_id = f"unknown_face_{number}"
        while self.get_person(unknown_id):
            number += 1
            unknown_id = f"unknown_face_{number}"
        self.create_person(unknown_id, kind="unknown", person_id=unknown_id)
        self.add_embedding(unknown_id, avg, snapshot_path=snapshot_path)
        pending_stats = self.conn.execute(
            "SELECT COUNT(*) AS n,MIN(observed_at) AS first_seen,MAX(observed_at) AS last_seen FROM sightings WHERE pending_key=?",
            (key,),
        ).fetchone()
        self.conn.execute(
            "UPDATE sightings SET person_id=?,pending_key=NULL WHERE pending_key=?",
            (unknown_id, key),
        )
        if pending_stats and pending_stats["n"]:
            self.conn.execute(
                "UPDATE people SET first_seen=?,last_seen=?,times_seen=? WHERE person_id=?",
                (pending_stats["first_seen"], pending_stats["last_seen"], int(pending_stats["n"]), unknown_id),
            )
        self.conn.execute("DELETE FROM pending_unknowns WHERE pending_key=?", (key,))
        self.conn.commit()
        return unknown_id, None

    def rename_person(self, person_id: str, name: str, relation: str | None = None, notes: str | None = None) -> None:
        person = self.get_person(person_id)
        if not person:
            raise KeyError(person_id)
        self.conn.execute(
            "UPDATE people SET name=?,relation=?,notes=?,kind=CASE WHEN kind='unknown' THEN 'person' ELSE kind END WHERE person_id=?",
            (name.strip(), person["relation"] if relation is None else relation.strip(), person["notes"] if notes is None else notes.strip(), person_id),
        )
        self.conn.commit()

    def merge_people(self, source_id: str, target_id: str) -> None:
        if source_id == target_id:
            raise ValueError("source and target must differ")
        source, target = self.get_person(source_id), self.get_person(target_id)
        if not source or not target:
            raise KeyError("Both source and target IDs must exist")
        self.conn.execute("UPDATE embeddings SET person_id=? WHERE person_id=?", (target_id, source_id))
        self.conn.execute("UPDATE sightings SET person_id=? WHERE person_id=?", (target_id, source_id))
        self.conn.execute(
            "UPDATE people SET first_seen=CASE WHEN first_seen IS NULL THEN ? WHEN ? IS NULL THEN first_seen ELSE MIN(first_seen,?) END, "
            "last_seen=CASE WHEN last_seen IS NULL THEN ? WHEN ? IS NULL THEN last_seen ELSE MAX(last_seen,?) END, times_seen=times_seen+? WHERE person_id=?",
            (source["first_seen"], target["first_seen"], source["first_seen"], source["last_seen"], target["last_seen"], source["last_seen"], source["times_seen"], target_id),
        )
        self.conn.execute("DELETE FROM people WHERE person_id=?", (source_id,))
        self.conn.commit()

    def split_person(self, person_id: str, embedding_ids: list[int], new_name: str) -> str:
        if not embedding_ids:
            raise ValueError("Provide at least one embedding ID to split")
        person = self.get_person(person_id)
        if not person:
            raise KeyError(person_id)
        placeholders = ",".join("?" for _ in embedding_ids)
        rows = self.conn.execute(
            f"SELECT * FROM embeddings WHERE person_id=? AND embedding_id IN ({placeholders})",
            [person_id, *embedding_ids],
        ).fetchall()
        if len(rows) != len(set(embedding_ids)):
            raise ValueError("One or more embedding IDs do not belong to this person")
        marks = ",".join("?" for _ in embedding_ids)
        moved_sightings = self.conn.execute(
            f"SELECT COUNT(*) AS n,MIN(observed_at) AS first_seen,MAX(observed_at) AS last_seen FROM sightings WHERE embedding_id IN ({marks}) AND person_id=?",
            [*embedding_ids, person_id],
        ).fetchone()
        new_id = self.create_person(new_name, person["relation"], person["notes"], kind="person")
        for row in rows:
            self.conn.execute("UPDATE embeddings SET person_id=? WHERE embedding_id=?", (new_id, row["embedding_id"]))
            self.conn.execute("UPDATE sightings SET person_id=? WHERE embedding_id=?", (new_id, row["embedding_id"]))
        if moved_sightings and moved_sightings["n"]:
            self.conn.execute(
                "UPDATE people SET first_seen=?,last_seen=?,times_seen=? WHERE person_id=?",
                (moved_sightings["first_seen"], moved_sightings["last_seen"], int(moved_sightings["n"]), new_id),
            )
            self.conn.execute(
                "UPDATE people SET times_seen=MAX(0,times_seen-?) WHERE person_id=?",
                (int(moved_sightings["n"]), person_id),
            )
        self.conn.commit()
        return new_id

    def delete_person(self, person_id: str) -> list[str]:
        if not self.get_person(person_id):
            raise KeyError(person_id)
        paths = [r[0] for r in self.conn.execute("SELECT snapshot_path FROM embeddings WHERE person_id=? AND snapshot_path IS NOT NULL", (person_id,))]
        paths.extend(r[0] for r in self.conn.execute("SELECT snapshot_path FROM sightings WHERE person_id=? AND snapshot_path IS NOT NULL", (person_id,)))
        self.conn.execute("DELETE FROM people WHERE person_id=?", (person_id,))
        self.conn.commit()
        return list(dict.fromkeys(paths))

    def calibration_scores(self) -> tuple[list[float], list[float]]:
        rows = self.conn.execute("SELECT person_id,vector FROM embeddings JOIN people USING(person_id) WHERE kind='person' ORDER BY person_id").fetchall()
        same: list[float] = []
        different: list[float] = []
        vectors = [(r["person_id"], unpack_embedding(r["vector"])) for r in rows]
        for i, (pid_a, vec_a) in enumerate(vectors):
            for pid_b, vec_b in vectors[i + 1:]:
                score = float(np.dot(vec_a, vec_b))
                (same if pid_a == pid_b else different).append(score)
        return same, different

    def close_pending_and_wal(self) -> None:
        self.conn.commit()
        self.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
