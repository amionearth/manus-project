"""Real-model integration tests. Enable with RUN_SLOW=1.

These load the actual face, memory and voice models; they are slow and are
skipped by default. Nothing here is mocked.
"""
from __future__ import annotations

import os
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(os.environ.get("RUN_SLOW") != "1", reason="set RUN_SLOW=1 for real-model tests")

ROOT = Path(__file__).resolve().parent.parent
MODULES = ROOT.parent / "ai"


def test_face_identify_real_model(tmp_path):
    from comem.adapters.face import FaceAdapter
    from comem.config import Config

    cfg = Config.load(_config(tmp_path))
    face = FaceAdapter(cfg)
    image = MODULES / "face_identifier" / "captures" / "capture_20261212_224003_620878.jpg"
    if not image.exists():
        pytest.skip("sample capture not present")
    result = face.identify(image)
    assert result["module"] == "face_identifier"
    assert isinstance(result["faces"], list)
    print("faces detected:", len(result["faces"]),
          [f.get("status") for f in result["faces"]])


def test_memory_ingest_and_query(tmp_path):
    from comem.adapters.memory import MemoryAdapter
    from comem.config import Config

    cfg = Config.load(_config(tmp_path))
    mem = MemoryAdapter(cfg)
    mem.ingest_text({
        "source": "user", "person_id": None, "text": "I left my keys on the kitchen table.",
        "time": "2026-12-13T10:00:00+05:30", "display_label": "patient",
    })
    result = mem.query("Where are my keys?")
    assert "detail" in result and "spoken" in result
    print("memory answer:", result["spoken"], "abstained:", result["detail"]["abstained"])


def _config(tmp_path) -> Path:
    from conftest import write_config

    return write_config(tmp_path, enable_modules=True)


def test_voice_pipeline_end_to_end(tmp_path):
    from comem.service import ComemService
    from comem import jobs as jobmod

    audio = MODULES / "voice-system" / "tests" / "audio" / "convo_ami_nik.wav"
    if not audio.exists():
        pytest.skip("voice test audio not present")
    svc = ComemService(_config(tmp_path), start_background=False)
    try:
        ami = svc.registry.create_person("Ami", "self")
        nik = svc.registry.create_person("Nik", "friend of ami")
        svc.registry.link(ami["person_id"], "voice", "p_ami", external_label="ami", status="confirmed")
        svc.registry.link(nik["person_id"], "voice", "p_nik", external_label="nik", status="confirmed")

        env = svc.capture(device_id="test", modality="audio", filename="convo.wav",
                          data=audio.read_bytes(), captured_at="2026-12-12T21:09:19+05:30")
        job = jobmod.claim_next(svc.store, "test-worker")
        assert job and job["job_type"] == "voice.process"
        svc.pool._run(job)

        job_row = svc.store.one("SELECT * FROM jobs WHERE job_id=?", (job["job_id"],))
        assert job_row["status"] == "completed", job_row["error"]
        detail = svc.event_detail(env["event_id"])
        utterances = detail["utterances"]
        assert len(utterances) >= 5
        labels = {u["display_label"] for u in utterances if u["display_label"]}
        print("utterances:", len(utterances), "labels:", labels)
        assert any("ami" in l.lower() for l in labels), labels

        answer = svc.assistant.ask("What did someone say about my daughter?")
        print("answer:", answer["spoken_answer"], "| abstained:", answer["abstained"],
              "| citations:", len(answer["citations"]))
        assert answer["spoken_answer"]
        assert isinstance(answer["citations"], list)
    finally:
        svc.stop()

