import sqlite3

import numpy as np

from face_identifier.db import FaceMemoryDB
from face_identifier.migrate_legacy import migrate


def test_migration_backs_up_preserves_source_and_maps_unknowns(tmp_path):
    source = tmp_path / "face_memory.db"
    target = tmp_path / "new_face_memory.db"
    ami_vector = np.linspace(0.1, 0.8, 16, dtype="<f4")
    unknown_vector = np.linspace(0.8, 0.1, 16, dtype="<f4")
    conn = sqlite3.connect(source)
    conn.execute("CREATE TABLE people(person_id TEXT, name TEXT, relation TEXT, notes TEXT, consent INTEGER)")
    conn.execute("INSERT INTO people VALUES('old_1','Ami','friend','test profile',0)")
    conn.execute("INSERT INTO people VALUES('old_unknown','Unknown1','','',0)")
    conn.execute("CREATE TABLE face_embeddings(person_id TEXT, embedding BLOB, snapshot_path TEXT)")
    conn.execute("INSERT INTO face_embeddings VALUES('old_1',?,NULL)", (ami_vector.tobytes(),))
    conn.execute("INSERT INTO face_embeddings VALUES('old_unknown',?,NULL)", (unknown_vector.tobytes(),))
    conn.commit()
    conn.close()

    result = migrate(source, target)
    assert result["people_imported"] == 2
    assert result["embeddings_imported"] == 2
    backup = result["backup"]
    assert backup and (tmp_path / (source.stem + ".backup_" + backup.split(".backup_")[1])).exists()

    old = sqlite3.connect(source)
    assert old.execute("SELECT COUNT(*) FROM people").fetchone()[0] == 2
    old.close()

    db = FaceMemoryDB(target)
    try:
        profiles = db.list_people()
        assert len(profiles) == 2
        ami = next(profile for profile in profiles if profile["name"] == "Ami")
        unknown = next(profile for profile in profiles if profile["person_id"] == "unknown_face_1")
        assert unknown["kind"] == "unknown"
        assert "consent" not in ami
        assert "consent" not in unknown
        imported_gallery = db.gallery()
        assert len(imported_gallery) == 1
        np.testing.assert_allclose(imported_gallery[0]["vector"], ami_vector / np.linalg.norm(ami_vector), atol=1e-6)
    finally:
        db.close()


def test_existing_database_with_legacy_column_remains_usable(tmp_path):
    path = tmp_path / "previous_release.db"
    db = FaceMemoryDB(path)
    db.close()
    conn = sqlite3.connect(path)
    conn.execute("ALTER TABLE people ADD COLUMN consent INTEGER NOT NULL DEFAULT 0")
    conn.commit()
    conn.close()

    db = FaceMemoryDB(path)
    try:
        person_id = db.create_person("Legacy profile")
        db.add_embedding(person_id, np.array([1.0, 0.0, 0.0, 0.0], dtype=np.float32))
        assert db.get_person(person_id)["consent"] == 0
        assert [item["person_id"] for item in db.gallery()] == [person_id]
    finally:
        db.close()
