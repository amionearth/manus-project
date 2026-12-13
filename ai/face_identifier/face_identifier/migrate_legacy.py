from __future__ import annotations

import argparse
from datetime import datetime
from pathlib import Path
import json
import re
import shutil
import sqlite3
import sys
import uuid

import numpy as np

from .db import FaceMemoryDB

PERSON_ID_KEYS = ("person_id", "identity_id", "personid", "identity", "id")
NAME_KEYS = ("name", "person_name", "label", "identity_name")
EMBEDDING_KEYS = ("embedding", "embeddings", "feature", "features", "descriptor", "vector", "face_embedding")
RELATION_KEYS = ("relation", "relationship", "relationship_to_wearer")
NOTE_KEYS = ("notes", "note", "description")


def _norm(value: str) -> str:
    return value.strip().lower().replace("-", "_").replace(" ", "_")


def _column(columns: list[str], choices: tuple[str, ...]) -> str | None:
    lookup = {_norm(name): name for name in columns}
    for key in choices:
        if _norm(key) in lookup:
            return lookup[_norm(key)]
    return None


def _decode_embedding(value: object) -> np.ndarray | None:
    if value is None:
        return None
    try:
        if isinstance(value, bytes):
            if value.startswith(b"[") or value.startswith(b"{"):
                value = value.decode("utf-8")
            else:
                for dtype in ("<f4", "<f8"):
                    arr = np.frombuffer(value, dtype=dtype)
                    if arr.size >= 8 and np.isfinite(arr).all() and np.linalg.norm(arr) > 0:
                        return arr.astype(np.float32)
                return None
        if isinstance(value, str):
            try:
                parsed = json.loads(value)
            except json.JSONDecodeError:
                parsed = [float(part) for part in value.replace(",", " ").strip("[]() ").split()]
            arr = np.asarray(parsed, dtype=np.float32).reshape(-1)
        else:
            arr = np.asarray(value, dtype=np.float32).reshape(-1)
        if arr.size < 8 or not np.isfinite(arr).all() or np.linalg.norm(arr) <= 0:
            return None
        return arr
    except (ValueError, TypeError, UnicodeDecodeError):
        return None


def _quote(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'


def migrate(source: Path, target: Path) -> dict[str, object]:
    source = source.expanduser().resolve()
    target = target.expanduser().resolve()
    if not source.is_file():
        raise FileNotFoundError(source)
    if source == target:
        raise ValueError("Source and target database must be different files")
    backup = source.with_name(source.stem + ".backup_" + datetime.now().strftime("%Y%m%d_%H%M%S_%f") + source.suffix)
    shutil.copy2(source, backup)
    old = sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)
    old.row_factory = sqlite3.Row
    dest = FaceMemoryDB(target)
    imported_people: dict[str, str] = {}
    person_count = 0
    embedding_count = 0
    ignored_tables: list[str] = []
    try:
        tables = [r[0] for r in old.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
        table_info = {table: [row["name"] for row in old.execute(f"PRAGMA table_info({_quote(table)})")] for table in tables}
        # Import profile-shaped tables first.
        for table in tables:
            cols = table_info[table]
            name_col = _column(cols, NAME_KEYS)
            id_col = _column(cols, PERSON_ID_KEYS)
            embed_col = _column(cols, EMBEDDING_KEYS)
            if not name_col or not id_col or embed_col:
                continue
            for row in old.execute(f"SELECT * FROM {_quote(table)}"):
                old_id = str(row[id_col])
                name = str(row[name_col] or "").strip()
                if not name:
                    continue
                relation_col = _column(cols, RELATION_KEYS)
                notes_col = _column(cols, NOTE_KEYS)
                kind_col = _column(cols, ("kind", "type", "category", "identity_type"))
                legacy_kind = str(row[kind_col] or "").casefold() if kind_col else ""
                unknown_match = re.match(r"unknown(?:_face)?[\s_-]*(\d+)?$", name, re.IGNORECASE)
                is_unknown = "unknown" in legacy_kind or unknown_match is not None
                if is_unknown:
                    number = int(unknown_match.group(1)) if unknown_match and unknown_match.group(1) else int(dest.conn.execute("SELECT COUNT(*) FROM people WHERE kind='unknown'").fetchone()[0]) + 1
                    new_id = f"unknown_face_{number}"
                    while dest.get_person(new_id):
                        number += 1
                        new_id = f"unknown_face_{number}"
                    new_name, kind = new_id, "unknown"
                else:
                    new_id = "p_" + uuid.uuid4().hex[:10]
                    new_name, kind = name, "person"
                dest.create_person(new_name, str(row[relation_col] or "") if relation_col else "", str(row[notes_col] or "") if notes_col else "", kind=kind, person_id=new_id)
                imported_people[old_id] = new_id
                person_count += 1

        # Import vector rows. Resolve IDs from the row or match a name when present.
        for table in tables:
            cols = table_info[table]
            embedding_col = _column(cols, EMBEDDING_KEYS)
            if not embedding_col:
                continue
            id_col = _column(cols, PERSON_ID_KEYS)
            name_col = _column(cols, NAME_KEYS)
            snapshot_col = _column(cols, ("snapshot_path", "snapshot", "image_path", "photo_path"))
            created_col = _column(cols, ("created_at", "timestamp", "time", "date"))
            for row in old.execute(f"SELECT * FROM {_quote(table)}"):
                vector = _decode_embedding(row[embedding_col])
                if vector is None:
                    continue
                old_id = str(row[id_col]) if id_col and row[id_col] is not None else None
                new_id = imported_people.get(old_id or "")
                if new_id is None and name_col and row[name_col]:
                    name = str(row[name_col]).strip()
                    new_id = next((p["person_id"] for p in dest.list_people() if p["name"].casefold() == name.casefold()), None)
                    if new_id is None:
                        new_id = dest.create_person(name)
                        person_count += 1
                if new_id is None:
                    continue
                created = str(row[created_col]) if created_col and row[created_col] else None
                snapshot = str(row[snapshot_col]) if snapshot_col and row[snapshot_col] else None
                dest.add_embedding(new_id, vector, snapshot_path=snapshot, source_file=None, created_at=created)
                embedding_count += 1
            continue
        for table in tables:
            if not _column(table_info[table], EMBEDDING_KEYS):
                ignored_tables.append(table)
        return {"source": str(source), "backup": str(backup), "target": str(target), "people_imported": person_count, "embeddings_imported": embedding_count, "tables_without_vectors_or_profile_shape": ignored_tables, "note": "The source schema was never modified. Review skipped/orphaned tables and verify imported profile IDs and vector units before using recognition."}
    finally:
        old.close()
        dest.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Back up and migrate a legacy face-memory SQLite database")
    parser.add_argument("--source", required=True, help="Existing face_memory.db (read-only source)")
    parser.add_argument("--target", required=True, help="New module database path")
    args = parser.parse_args(argv)
    try:
        result = migrate(Path(args.source), Path(args.target))
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except Exception as exc:
        print(f"Migration failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
