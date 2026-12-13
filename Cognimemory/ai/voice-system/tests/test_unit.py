"""Fast unit tests: no models are loaded, so this runs in about a second."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from voice_labeler.config import Config  # noqa: E402
from voice_labeler.db import VoiceStore, normalize  # noqa: E402
from voice_labeler.matcher import Matcher, display_label  # noqa: E402
from voice_labeler.utterances import build_utterances, speaker_at  # noqa: E402


@pytest.fixture()
def cfg() -> Config:
    c = Config.load(ROOT / "config.yaml")
    return c


@pytest.fixture()
def store(tmp_path) -> VoiceStore:
    return VoiceStore(tmp_path / "test.db")


def vec(angle_deg: float, dim: int = 16) -> np.ndarray:
    """A unit vector at `angle_deg` from the first axis."""
    a = np.deg2rad(angle_deg)
    v = np.zeros(dim, dtype=np.float32)
    v[0] = np.cos(a)
    v[1] = np.sin(a)
    return normalize(v)


# --------------------------------------------------------------------- config
def test_config_defaults_and_dotted_access(cfg):
    assert cfg.get("stt.model") == "small"
    assert cfg.get("matching.identified_threshold") > cfg.get("matching.uncertain_threshold")
    assert cfg.get("does.not.exist", 42) == 42


def test_config_path_resolves_relative(tmp_path):
    cfg_file = tmp_path / "c.yaml"
    cfg_file.write_text("storage:\n  db_path: data/x.db\n", encoding="utf-8")
    c = Config.load(cfg_file)
    assert c.path("storage.db_path") == (tmp_path / "data" / "x.db").resolve()


# ------------------------------------------------------------------------ db
def test_person_ids_are_readable_and_unique(store):
    a = store.add_person("ami", "self")
    b = store.add_person("Nik", "friend of ami")
    c = store.add_person("ami", "self")          # same name again -> suffixed id
    assert a == "p_ami"
    assert b == "p_nik"
    assert c == "p_ami_2"
    assert store.find_person_by_name("nik")["person_id"] == "p_nik"


def test_voiceprints_and_centroid(store):
    pid = store.add_person("ami", "self")
    store.add_voiceprint(pid, vec(0))
    store.add_voiceprint(pid, vec(10))
    centroid = store.centroids()[pid]
    assert abs(float(np.linalg.norm(centroid)) - 1.0) < 1e-5
    assert float(np.dot(centroid, vec(5))) > 0.99


def test_delete_person_removes_voiceprints(store):
    pid = store.add_person("ami", "self")
    store.add_voiceprint(pid, vec(0))
    assert store.delete_person(pid) is True
    assert store.get_person(pid) is None
    assert store.voiceprints(pid) == []


# -------------------------------------------------------------------- matcher
def test_display_label_rules():
    assert display_label("ami", "self") == "ami"
    assert display_label("nik", "friend of ami") == "nik (friend of ami)"
    assert display_label("", "") == "unknown"


def test_identified_when_above_threshold(cfg, store):
    pid = store.add_person("ami", "self")
    store.add_voiceprint(pid, vec(0))
    m = Matcher(cfg, store)
    res = m.match(vec(5), speech_s=10.0)      # cos ~0.996
    assert res["status"] == "identified"
    assert res["person_id"] == pid
    assert res["display_label"] == "ami"


def test_uncertain_band_keeps_name_empty(cfg, store):
    cfg.set("matching.identified_threshold", 0.7)
    cfg.set("matching.uncertain_threshold", 0.4)
    pid = store.add_person("ami", "self")
    store.add_voiceprint(pid, vec(0))
    m = Matcher(cfg, store)
    res = m.match(vec(50), speech_s=10.0)     # cos 0.64 -> middle band
    assert res["status"] == "uncertain"
    assert res["name"] == ""
    assert res["best_guess"] == "ami"
    assert res["person_id"] is None


def test_short_speech_is_always_uncertain(cfg, store):
    cfg.set("matching.min_speech_s", 3.0)
    pid = store.add_person("ami", "self")
    store.add_voiceprint(pid, vec(0))
    m = Matcher(cfg, store)
    res = m.match(vec(0), speech_s=1.2)       # perfect match but too short
    assert res["status"] == "uncertain"
    assert res["name"] == ""


def test_unknown_voice_is_persistent(cfg, store):
    pid = store.add_person("ami", "self")
    store.add_voiceprint(pid, vec(0))
    m = Matcher(cfg, store)
    first = m.match(vec(90), speech_s=8.0)    # cos 0 with ami -> unknown
    assert first["status"] == "unknown"
    assert first["display_label"] == "unknown_voice_1"
    again = m.match(vec(88), speech_s=8.0)    # same stranger later
    assert again["person_id"] == first["person_id"]
    other = m.match(vec(180), speech_s=8.0)   # a different stranger
    assert other["display_label"] == "unknown_voice_2"


def test_adaptive_update_only_when_enabled_and_confident(cfg, store):
    pid = store.add_person("ami", "self")
    store.add_voiceprint(pid, vec(0))
    m = Matcher(cfg, store)
    assert m.maybe_adapt(pid, 0.99, vec(0)) is False          # disabled by default
    cfg.set("adaptive_voiceprint.enabled", True)
    assert m.maybe_adapt(pid, 0.50, vec(0)) is False          # not confident
    assert m.maybe_adapt(pid, 0.99, vec(0)) is True
    assert store.count_voiceprints(pid) == 2


# ----------------------------------------------------------------- utterances
def test_speaker_at_handles_gaps():
    turns = [(0.0, 1.0, "A"), (1.5, 2.5, "B")]
    assert speaker_at(turns, 0.5) == "A"
    assert speaker_at(turns, 2.0) == "B"
    assert speaker_at(turns, 1.2) is None


def test_build_utterances_groups_and_flags_overlap(cfg):
    words = [
        {"start": 0.0, "end": 0.4, "word": " Hello"},
        {"start": 0.4, "end": 0.9, "word": " there."},
        {"start": 3.0, "end": 3.4, "word": " Yes."},
    ]
    exclusive = [(0.0, 1.0, "SPEAKER_00"), (2.8, 3.6, "SPEAKER_01")]
    regular = exclusive + [(0.5, 0.8, "SPEAKER_01")]   # short simultaneous speech
    status = {
        "SPEAKER_00": {"person_id": "p_ami", "display_label": "ami", "match_score": 0.8},
        "SPEAKER_01": {"person_id": "p_nik", "display_label": "nik (friend of ami)", "match_score": 0.7},
    }
    utts = build_utterances(words, exclusive, regular, status, cfg)
    assert len(utts) == 2
    assert utts[0]["text"] == "Hello there."
    assert utts[0]["speaker_key"] == "SPEAKER_00"
    assert utts[0]["overlap"] is True          # SPEAKER_01 overlaps 0.5-0.8
    assert utts[1]["display_label"] == "nik (friend of ami)"
    assert [u["id"] for u in utts] == [1, 2]


# ------------------------------------------------------------- relabel at read
def test_render_transcript_uses_new_name(tmp_path, cfg, store):
    from voice_labeler.pipeline import VoiceLabeler

    pid = store.add_person("unknown_voice_1", "", kind="unknown")
    transcript = {
        "speakers": [{"speaker_key": "SPEAKER_00", "person_id": pid, "display_label": "unknown_voice_1"}],
        "utterances": [{"id": 1, "person_id": pid, "display_label": "unknown_voice_1", "text": "hi"}],
    }
    path = tmp_path / "t.json"
    path.write_text(json.dumps(transcript), encoding="utf-8")

    lab = object.__new__(VoiceLabeler)          # skip model loading
    lab.store = store
    lab.rename_person(pid, "nik", "friend of ami")
    out = lab.render_transcript(path)
    assert out["speakers"][0]["display_label"] == "nik (friend of ami)"
    assert out["speakers"][0]["status"] == "identified"
    assert out["utterances"][0]["display_label"] == "nik (friend of ami)"
