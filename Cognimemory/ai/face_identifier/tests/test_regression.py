import numpy as np

from face_identifier.db import FaceMemoryDB, normalize_embedding
from face_identifier.core import FaceIdentifier


def test_distinct_people_do_not_match_each_other(tmp_path):
    db = FaceMemoryDB(tmp_path / "regression.db")
    try:
        p_ami = db.create_person("ami")
        p_nik = db.create_person("nik")
        # Orthogonal normalized vectors model two distinct recognition outputs.
        ami_vector = np.array([1.0, 0.0, 0.0, 0.0], dtype=np.float32)
        nik_vector = np.array([0.0, 1.0, 0.0, 0.0], dtype=np.float32)
        db.add_embedding(p_ami, ami_vector)
        db.add_embedding(p_nik, nik_vector)
        identifier = FaceIdentifier.__new__(FaceIdentifier)
        identifier.config = {"matching": {"cosine_threshold": 0.55, "uncertain_band": 0.05, "min_margin": 0.06, "top_k": 3}}
        identifier.db = db
        gallery = db.gallery()
        candidates = identifier._candidates(nik_vector, gallery)
        status, best, score, _ = identifier._decision(candidates)
        assert best["person_id"] == p_nik
        assert status == "identified"
        assert score > 0.99
        assert next(item for item in candidates if item["person_id"] == p_ami)["score"] < 0.01
    finally:
        db.close()


def test_unknown_embedding_does_not_become_identity_after_one_sighting(tmp_path):
    db = FaceMemoryDB(tmp_path / "unknown.db")
    try:
        stranger = normalize_embedding(np.array([0.2, 0.8, 0.3, 0.1], dtype=np.float32))
        person_id, pending = db.observe_unknown(stranger, threshold=0.7, min_sightings=2)
        assert person_id is None
        assert pending
        person_id, pending = db.observe_unknown(stranger, threshold=0.7, min_sightings=2)
        assert person_id is not None
        assert person_id.startswith("unknown_face_")
        assert pending is None
    finally:
        db.close()


def test_zero_and_nonfinite_embeddings_are_rejected():
    for vector in (np.zeros(8, dtype=np.float32), np.array([np.nan] * 8, dtype=np.float32)):
        try:
            normalize_embedding(vector)
        except ValueError:
            pass
        else:
            raise AssertionError("invalid embedding should not be accepted")


def test_renaming_unknown_cluster_promotes_it_and_refreshes_labels(tmp_path):
    db = FaceMemoryDB(tmp_path / "labels.db")
    try:
        person_id = db.create_person("unknown_face_1", kind="unknown", person_id="unknown_face_1")
        identifier = FaceIdentifier.__new__(FaceIdentifier)
        identifier.db = db
        saved = {"faces": [{"person_id": person_id, "name": None, "status": "unknown", "top_k": []}]}
        db.rename_person(person_id, "Ami", relation="friend")
        refreshed = identifier.resolve_result_labels(saved)
        assert db.get_person(person_id)["kind"] == "person"
        assert refreshed["faces"][0]["name"] == "Ami"
        assert refreshed["faces"][0]["relation"] == "friend"
        assert refreshed["faces"][0]["status"] == "identified"
        assert saved["faces"][0]["name"] is None
    finally:
        db.close()


def test_uncertain_result_does_not_reveal_candidate_names(tmp_path):
    db = FaceMemoryDB(tmp_path / "uncertain.db")
    try:
        person_id = db.create_person("Ami", relation="friend")
        identifier = FaceIdentifier.__new__(FaceIdentifier)
        identifier.db = db
        saved = {"faces": [{"status": "uncertain", "top_k": [{"person_id": person_id, "score": 0.57, "name": "Ami"}]}]}
        refreshed = identifier.resolve_result_labels(saved)
        assert refreshed["faces"][0]["top_k"] == [{"person_id": person_id, "score": 0.57}]
    finally:
        db.close()


def test_enroll_image_creates_labeled_gallery_profile(tmp_path):
    db = FaceMemoryDB(tmp_path / "camera_enroll.db")
    try:
        identifier = FaceIdentifier.__new__(FaceIdentifier)
        identifier.db = db
        face = {"face_id": 1, "bbox": [10.0, 10.0, 80.0, 80.0], "quality": {"usable": True, "score": 0.9}}
        vector = np.array([1.0, 0.0, 0.0, 0.0], dtype=np.float32)
        identifier._analyze = lambda image: ({"source": {"image_path": str(image)}, "faces": [face]}, [vector])
        identifier._read_image = lambda image: (np.zeros((100, 100, 3), dtype=np.uint8), str(image))
        identifier._snapshot = lambda frame, bbox: None

        enrolled = identifier.enroll_image("camera_capture.jpg", "Ami", "friend")

        assert enrolled["name"] == "Ami"
        assert db.get_person(enrolled["person_id"])["relation"] == "friend"
        gallery = db.gallery()
        assert len(gallery) == 1
        assert gallery[0]["person_id"] == enrolled["person_id"]
        assert db.conn.execute("SELECT status FROM sightings").fetchone()[0] == "enrolled"
    finally:
        db.close()
