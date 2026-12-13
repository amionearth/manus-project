"""Integration tests with the real models (~2-3 minutes). Run with RUN_SLOW=1."""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from voice_labeler.config import Config  # noqa: E402
from voice_labeler.pipeline import VoiceLabeler  # noqa: E402

AUDIO = ROOT / "tests" / "audio"
pytestmark = pytest.mark.skipif(
    os.environ.get("RUN_SLOW") != "1", reason="set RUN_SLOW=1 to run model-based tests"
)


@pytest.fixture(scope="module")
def lab(tmp_path_factory) -> VoiceLabeler:
    tmp = tmp_path_factory.mktemp("it")
    cfg = Config.load()
    cfg.set("storage.db_path", str(tmp / "it.db"))
    cfg.set("storage.output_dir", str(tmp / "out"))
    cfg.set("logging.file", str(tmp / "it.log"))
    cfg_path = tmp / "config.yaml"
    cfg.save(cfg_path)
    labeler = VoiceLabeler(cfg_path)
    labeler.enroll("ami", "self", AUDIO / "enroll_ami.wav")
    labeler.enroll("nik", "friend of ami", AUDIO / "enroll_nik.wav")
    return labeler


def test_silence_is_almost_free(lab):
    result = lab.process_audio(AUDIO / "silence_test.wav")
    assert result["speakers"] == []
    assert result["utterances"] == []
    assert result["timings"]["diarization_s"] == 0.0      # models were never run
    assert result["timings"]["realtime_factor"] < 0.2


def test_two_enrolled_speakers_are_identified(lab):
    result = lab.process_audio(AUDIO / "turns_test.wav")
    labels = {s["display_label"]: s["status"] for s in result["speakers"]}
    assert labels.get("ami") == "identified"
    assert labels.get("nik (friend of ami)") == "identified"
    assert result["utterances"]
    assert all(u["person_id"] for u in result["utterances"])
    assert result["source"]["sha256"]


def test_stranger_becomes_unknown_voice(lab):
    result = lab.process_audio(AUDIO / "stranger_test.wav")
    statuses = {s["display_label"]: s["status"] for s in result["speakers"]}
    unknown = [k for k, v in statuses.items() if v == "unknown"]
    assert unknown, f"expected an unknown voice, got {statuses}"
    assert unknown[0].startswith("unknown_voice_")


def test_output_contract_fields(lab):
    result = lab.process_audio(AUDIO / "turns_test.wav")
    assert set(result) >= {"module", "version", "source", "speakers", "utterances", "timings"}
    assert result["module"] == "voice_labeler"
    assert set(result["timings"]) >= {"vad_s", "diarization_s", "stt_s", "matching_s", "realtime_factor"}
    for s in result["speakers"]:
        assert set(s) >= {"speaker_key", "person_id", "name", "relation", "display_label",
                          "status", "match_score", "best_guess", "total_speech_s"}
    for u in result["utterances"]:
        assert set(u) >= {"id", "start", "end", "speaker_key", "person_id", "display_label",
                          "text", "label_confidence", "overlap"}


def test_cancellation_between_stages(lab):
    import threading

    from voice_labeler.pipeline import CancelledError

    event = threading.Event()
    event.set()
    with pytest.raises(CancelledError):
        lab.process_audio(AUDIO / "turns_test.wav", cancel_event=event)
