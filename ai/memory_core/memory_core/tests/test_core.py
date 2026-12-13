from __future__ import annotations

import hashlib
import json
import re
import shutil
from pathlib import Path

import pytest
import yaml

from memory_core import MemoryCore
from memory_core.model_runner import LocalModelRunner
from seed_data.generate import build_database, make_records


PROJECT_ROOT = Path(__file__).resolve().parents[1]
CONFIG_SOURCE = PROJECT_ROOT / "config.yaml"


@pytest.fixture(scope="session")
def seeded_database(tmp_path_factory):
    """Build the existing 40-input corpus once, with all inference kept offline."""
    root = tmp_path_factory.mktemp("memory-core-seed")
    (root / "contracts").symlink_to(PROJECT_ROOT / "contracts", target_is_directory=True)
    config = yaml.safe_load(CONFIG_SOURCE.read_text(encoding="utf-8"))
    config.setdefault("app", {})["log_file"] = str(root / "memory-core-test.log")
    runtime = config.setdefault("runtime", {})
    runtime.update(
        enabled=False,
        enable_extraction=False,
        enable_query_parse=False,
        embedding_provider="hash",
        allow_non_loopback=False,
    )
    config_path = root / "config.yaml"
    config_path.write_text(yaml.safe_dump(config), encoding="utf-8")

    records = make_records()
    assert len(records) == 40
    core, source_to_event = build_database(config_path, root / "generated")
    database_path = core.db_path
    core.close()
    return {
        "database_path": database_path,
        "config_path": config_path,
        "source_to_event": source_to_event,
        "records": records,
    }


@pytest.fixture
def core(tmp_path, seeded_database):
    """Give each test its own temporary copy of the deterministic seed DB."""
    database_path = tmp_path / "memory.sqlite3"
    shutil.copyfile(seeded_database["database_path"], database_path)
    instance = MemoryCore(seeded_database["config_path"], database_path=database_path)
    yield instance
    instance.close()


def test_all_40_seed_inputs_validate_and_invalid_contracts_are_rejected(core, seeded_database):
    records = seeded_database["records"]
    assert len(records) == 40
    for record in records:
        core.validate(record["kind"], record["payload"])

    invalid_text = dict(records[0]["payload"])
    invalid_text.pop("text")
    with pytest.raises(ValueError, match="invalid text contract"):
        core.validate("text", invalid_text)
    with pytest.raises(ValueError, match="unknown contract"):
        core.validate("not-a-contract", {})


def test_ingestion_persists_raw_source_and_finishes_all_three_job_steps(core):
    payload = {
        "source_id": "pytest-three-step-input",
        "source": "user",
        "person_id": "ami",
        "display_label": "Ami",
        "text": "Ami left the blue notebook beside the window.",
        "time": "2025-01-02T09:30:00+00:00",
        "event_time": "2025-01-01T22:00:00+00:00",
    }
    source_id = core.ingest_text(payload)

    raw = core.conn.execute("SELECT * FROM raw_items WHERE source_id=?", (source_id,)).fetchone()
    assert raw is not None
    assert raw["raw_text"] == payload["text"]
    assert raw["modality"] == "text"
    assert raw["checksum"] == hashlib.sha256(payload["text"].encode("utf-8")).hexdigest()
    job = core.conn.execute("SELECT * FROM jobs WHERE source_id=?", (source_id,)).fetchone()
    assert (job["status"], job["step"], job["attempts"]) == ("queued", 0, 0)

    result = core.run_background(budget_seconds=30)
    job = core.conn.execute("SELECT * FROM jobs WHERE source_id=?", (source_id,)).fetchone()
    assert result == {"steps_run": 3, "errors": [], "remaining": 0}
    assert (job["status"], job["step"], job["attempts"]) == ("done", 2, 3)

    event = core.conn.execute(
        "SELECT e.* FROM events e JOIN event_sources es USING(event_id) WHERE es.source_id=?",
        (source_id,),
    ).fetchone()
    assert event is not None
    assert event["event_time"] == payload["event_time"]
    assert event["capture_start"] == payload["time"]
    assert payload["text"] in event["summary"]
    assert core.conn.execute("SELECT 1 FROM vectors WHERE event_id=?", (event["event_id"],)).fetchone()
    assert core.conn.execute(
        "SELECT 1 FROM events_fts WHERE event_id=? AND summary MATCH 'notebook'", (event["event_id"],)
    ).fetchone()


def test_raw_source_provenance_and_observed_said_inferred_are_distinct(core):
    text_raw = core.conn.execute("SELECT * FROM raw_items WHERE source_id='seed-01'").fetchone()
    assert text_raw["modality"] == "text"
    assert text_raw["raw_text"] == "Ami asked Nik, could you wash my car this weekend?"
    assert text_raw["checksum"] == hashlib.sha256(text_raw["raw_text"].encode("utf-8")).hexdigest()
    seed_event = core.conn.execute(
        "SELECT e.event_time,e.capture_start FROM events e JOIN event_sources es USING(event_id) WHERE es.source_id='seed-01'"
    ).fetchone()
    assert seed_event["event_time"] is None
    assert seed_event["capture_start"] == text_raw["captured_at"]

    speech = core.conn.execute(
        "SELECT u.*,a.kind AS assertion_kind,a.source_id AS assertion_source "
        "FROM utterances u JOIN assertions a ON a.source_utterance_id=u.utterance_id "
        "WHERE u.source_id='seed-02' AND a.kind='said' LIMIT 1"
    ).fetchone()
    assert speech is not None
    assert speech["speaker_status"] == "identified"
    assert speech["person_id"] == "nik"
    assert speech["assertion_source"] == "seed-02"

    photo_assertions = core.conn.execute(
        "SELECT action,kind,source_id,claim_text FROM assertions WHERE source_id='seed-06'"
    ).fetchall()
    kinds = {row["kind"] for row in photo_assertions}
    assert {"observed", "inferred"}.issubset(kinds)
    observed = [row for row in photo_assertions if row["kind"] == "observed"]
    inferred = [row for row in photo_assertions if row["kind"] == "inferred"]
    assert any(row["action"] == "took tablet" for row in observed)
    assert any(row["action"] == "photo_caption" for row in inferred)
    assert all(row["source_id"] == "seed-06" for row in photo_assertions)

    event = core.get_event(core.conn.execute(
        "SELECT event_id FROM event_sources WHERE source_id='seed-06'"
    ).fetchone()[0])
    assert event is not None
    assert event["sources"][0]["file_path"] == "seed://photos/06.jpg"
    assert json.loads(event["sources"][0]["metadata_json"])["caption"].startswith("Camera observation")


def test_temporal_key_state_history_returns_latest_and_prior_evidence(core):
    states = core.conn.execute(
        "SELECT value,kind,valid_from,valid_to,source_event,source_id FROM states "
        "WHERE entity_id='obj_house_keys' AND attribute='location' ORDER BY valid_from"
    ).fetchall()
    assert [row["value"] for row in states] == ["kitchen table", "hall drawer", "coat pocket", "coat pocket"]
    assert [row["source_id"] for row in states] == ["seed-05", "seed-07", "seed-13", "seed-26"]
    assert all(states[i]["valid_to"] == states[i + 1]["valid_from"] for i in range(len(states) - 1))
    assert {row["kind"] for row in states} == {"said"}

    now = "2026-12-12T12:00:00+00:00"
    current = core.query("Where are the house keys now?", now=now)["detail"]
    previous = core.query("Where were the house keys before?", now=now)["detail"]
    assert current["claims"][0]["text"] == "house keys location was coat pocket."
    assert current["claims"][0]["kind"] == "said"
    assert current["claims"][0]["citation"]["source_id"] == "seed-26"
    assert previous["claims"][0]["text"] == "house keys location was hall drawer."
    assert previous["claims"][0]["citation"]["source_id"] == "seed-07"


def test_nik_and_nikhil_are_separate_speakers_with_cited_two_sentence_output(core):
    nik = core.query("What did Nik say?", now="2026-12-12T12:00:00+00:00")["detail"]
    nikhil_result = core.query("What did Nikhil say?", now="2026-12-12T12:00:00+00:00")
    nikhil = nikhil_result["detail"]

    assert nik["query_frame"]["speaker"] == "nik"
    assert "seed-11" not in {
        source["source_id"]
        for event_id in nik["retrieved_event_ids"]
        for source in core.get_event(event_id)["sources"]
    }
    assert nikhil["query_frame"]["speaker"] == "nikhil"
    assert len(nikhil["claims"]) == 1
    claim = nikhil["claims"][0]
    assert "I am Nikhil, not Nik" in claim["text"]
    assert claim["kind"] == "said"
    assert claim["citation"]["source_id"] == "seed-11"
    assert claim["citation"]["source_file"] == "seed://audio/11.wav"
    assert claim["citation"]["timestamp"]
    assert claim["citation"]["source_utterance_id"]
    assert len(re.split(r"(?<=[.!?…])\s+", nikhil_result["spoken"].strip())) <= 2


def test_uncertain_speaker_is_source_local_and_never_linked_to_nik(core):
    source_id = "pytest-uncertain-speaker"
    core.ingest_voice(
        {
            "source_id": source_id,
            "audio_path": "seed://audio/uncertain.wav",
            "captured_at": "2025-03-04T08:00:00+00:00",
            "utterances": [
                {
                    "person_id": "nik",
                    "display_label": "Possibly Nik",
                    "text": "I put the blue folder beside the lamp.",
                    "start": 0.0,
                    "end": 2.0,
                    "label_confidence": 0.42,
                    "status": "uncertain",
                }
            ],
        }
    )
    result = core.run_background(budget_seconds=30)
    assert result == {"steps_run": 3, "errors": [], "remaining": 0}

    event_id = core.conn.execute("SELECT event_id FROM event_sources WHERE source_id=?", (source_id,)).fetchone()[0]
    utterance = core.conn.execute("SELECT * FROM utterances WHERE source_id=?", (source_id,)).fetchone()
    assert utterance["speaker_status"] == "uncertain"
    assert utterance["person_id"] is None
    assert core.conn.execute("SELECT 1 FROM event_people WHERE event_id=?", (event_id,)).fetchone() is None
    assertion = core.conn.execute(
        "SELECT * FROM assertions WHERE source_id=? AND source_utterance_id=?", (source_id, utterance["utterance_id"])
    ).fetchone()
    assert assertion["kind"] == "said"
    assert assertion["subject_entity_id"] is None
    unknown = core.conn.execute(
        "SELECT * FROM entities WHERE entity_type='unknown' AND identity_status='uncertain' AND canonical_name='Possibly Nik'"
    ).fetchone()
    assert unknown is not None

    nik = core.query("What did Nik say?", now="2026-12-12T12:00:00+00:00")["detail"]
    assert event_id not in nik["retrieved_event_ids"]


def test_medication_answers_require_observed_evidence_and_otherwise_abstain(core):
    # There is an observed camera-backed tablet event on this date.
    observed = core.query(
        "Was my tablet taken on 2026-11-02?", now="2026-12-12T12:00:00+00:00"
    )["detail"]
    assert observed["claims"]
    assert all(claim["kind"] == "observed" for claim in observed["claims"])
    assert observed["claims"][0]["citation"]["source_id"] == "seed-06"

    # On 2026-11-08 there is only Ami's statement that she forgot the tablet.
    # Said evidence must not be promoted into a medication-taking answer.
    unsupported = core.query(
        "Was my tablet taken on 2026-11-08?", now="2026-12-12T12:00:00+00:00"
    )
    assert unsupported["detail"]["claims"] == []
    assert unsupported["detail"]["abstained"] is True
    assert "not sure" in unsupported["spoken"].casefold()


def test_did_i_take_wording_finds_available_observed_tablet_evidence(core):
    result = core.query(
        "Did I take my tablet on 2026-11-02?", now="2026-12-12T12:00:00+00:00"
    )["detail"]
    assert result["claims"]
    assert all(claim["kind"] == "observed" for claim in result["claims"])


def test_source_deletion_removes_derived_event_and_preserves_other_data(core):
    source_id = "seed-11"
    event_id = core.conn.execute("SELECT event_id FROM event_sources WHERE source_id=?", (source_id,)).fetchone()[0]
    assert core.get_event(event_id) is not None

    result = core.delete_source(source_id)
    assert result == {"source_id": source_id, "deleted": True, "requeued_surviving_sources": 0}
    assert core.conn.execute("SELECT 1 FROM raw_items WHERE source_id=?", (source_id,)).fetchone() is None
    assert core.get_event(event_id) is None
    assert core.conn.execute("SELECT 1 FROM vectors WHERE event_id=?", (event_id,)).fetchone() is None
    assert core.conn.execute("SELECT 1 FROM events_fts WHERE event_id=?", (event_id,)).fetchone() is None
    assert core.conn.execute("SELECT 1 FROM jobs WHERE source_id=?", (source_id,)).fetchone() is None


def test_deleting_one_shared_source_requeues_and_rebuilds_surviving_source(core):
    time = "2099-05-01T09:00:00+00:00"
    first = {"source_id": "pytest-shared-a", "source": "user", "person_id": "ami", "display_label": "Ami",
             "text": "Ami placed the red notebook on the kitchen table.", "time": time}
    second = {"source_id": "pytest-shared-b", "audio_path": "seed://audio/shared-b.wav", "captured_at": time,
              "utterances": [{"person_id": "ami", "display_label": "Ami", "text": "I found the red notebook on the kitchen table.",
                              "start": 0.0, "end": 3.0, "label_confidence": 0.99, "status": "identified"}]}
    core.ingest_text(first)
    core.ingest_voice(second)
    assert core.run_background(budget_seconds=30)["errors"] == []
    event_id = core.conn.execute("SELECT event_id FROM event_sources WHERE source_id=?", (first["source_id"],)).fetchone()[0]
    assert core.conn.execute("SELECT count(*) FROM event_sources WHERE event_id=?", (event_id,)).fetchone()[0] == 2

    result = core.delete_source(first["source_id"])
    assert result["requeued_surviving_sources"] == 1
    assert core.get_event(event_id) is None
    job = core.conn.execute("SELECT status,step FROM jobs WHERE source_id=?", (second["source_id"],)).fetchone()
    assert (job["status"], job["step"]) == ("queued", 0)
    assert core.conn.execute("SELECT 1 FROM raw_items WHERE source_id=?", (second["source_id"],)).fetchone()

    rebuilt = core.run_background(budget_seconds=30)
    assert rebuilt["errors"] == []
    new_event_id = core.conn.execute("SELECT event_id FROM event_sources WHERE source_id=?", (second["source_id"],)).fetchone()[0]
    assert core.get_event(new_event_id) is not None
    assert "red notebook" in core.get_event(new_event_id)["event"]["summary"]
    assert core.conn.execute("SELECT text FROM utterances WHERE source_id=?", (second["source_id"],)).fetchone()[0] == second["utterances"][0]["text"]


def test_person_deletion_cancels_queued_inputs_for_that_identity(core):
    source_id = "pytest-queued-person-delete"
    core.ingest_text({
        "source_id": source_id, "source": "family", "person_id": "nik", "display_label": "Nik",
        "text": "Nik will bring the blue folder tomorrow.", "time": "2099-05-02T09:00:00+00:00",
    })
    result = core.delete_person("nik")
    assert result["person_id"] == "nik"
    assert core.conn.execute("SELECT status FROM jobs WHERE source_id=?", (source_id,)).fetchone()[0] == "cancelled"
    assert core.conn.execute("SELECT payload_json FROM jobs WHERE source_id=?", (source_id,)).fetchone()[0] == "{}"
    assert core.run_background(budget_seconds=30)["steps_run"] == 0
    assert core.conn.execute("SELECT 1 FROM entities WHERE entity_id='nik'").fetchone() is None
    assert core.conn.execute("SELECT 1 FROM raw_items WHERE source_id=?", (source_id,)).fetchone()


def test_person_deletion_propagates_to_derived_records_but_retains_raw_sources(core):
    person_id = "nik"
    event_ids = {
        row[0]
        for row in core.conn.execute(
            "SELECT event_id FROM event_people WHERE person_id=? UNION "
            "SELECT event_id FROM utterances WHERE person_id=? UNION "
            "SELECT event_id FROM assertions WHERE subject_entity_id=? OR object_entity_id=? UNION "
            "SELECT event_id FROM event_keywords WHERE entity_id=? UNION "
            "SELECT source_event FROM states WHERE entity_id=? UNION "
            "SELECT event_id FROM commitments WHERE responsible_entity_id=?",
            (person_id, person_id, person_id, person_id, person_id, person_id, person_id),
        )
    }
    source_ids = {
        row[0]
        for event_id in event_ids
        for row in core.conn.execute("SELECT source_id FROM event_sources WHERE event_id=?", (event_id,))
    }
    assert event_ids

    result = core.delete_person(person_id)
    assert result["deleted_derived_events"] == len(event_ids)
    assert result["raw_sources_retained"] is True
    assert core.conn.execute("SELECT 1 FROM entities WHERE entity_id=?", (person_id,)).fetchone() is None
    assert not any(core.get_event(event_id) is not None for event_id in event_ids)
    assert all(core.conn.execute("SELECT 1 FROM raw_items WHERE source_id=?", (sid,)).fetchone() for sid in source_ids)
    assert not any(core.conn.execute("SELECT 1 FROM vectors WHERE event_id=?", (eid,)).fetchone() for eid in event_ids)


def test_rebuild_restores_fts_and_deterministic_vector_indexes(core, seeded_database):
    core.conn.execute("DELETE FROM events_fts")
    core.conn.execute("DELETE FROM utterances_fts")
    core.conn.execute("DELETE FROM vectors")
    core.conn.commit()
    assert core.conn.execute("SELECT count(*) FROM events_fts").fetchone()[0] == 0
    assert core.conn.execute("SELECT count(*) FROM vectors").fetchone()[0] == 0

    result = core.rebuild_indexes()
    assert result == {"events_indexed": 40, "utterances_indexed": 42}
    assert core.conn.execute("SELECT count(*) FROM vectors").fetchone()[0] == 40
    assert core.conn.execute("SELECT count(*) FROM events_fts").fetchone()[0] == 40
    assert core.conn.execute("SELECT count(*) FROM utterances_fts").fetchone()[0] == 42
    nikhil_event_id = seeded_database["source_to_event"]["seed-11"]
    assert core.conn.execute(
        "SELECT 1 FROM events_fts WHERE event_id=? AND summary MATCH 'Nikhil'", (nikhil_event_id,)
    ).fetchone()
    assert all(row[0] == 256 for row in core.conn.execute("SELECT dimensions FROM vectors"))
    assert {row[0] for row in core.conn.execute("SELECT DISTINCT model_key FROM vectors")} == {"hash-256"}


def test_model_endpoint_rejects_non_loopback_by_default():
    with pytest.raises(ValueError, match="loopback model endpoint"):
        LocalModelRunner(
            {"runtime": {"chat_base_url": "https://models.example.org/v1", "allow_non_loopback": False}}
        )


def test_json_schema_validation_retries_through_mocked_http_adapter(monkeypatch):
    responses = iter(
        [
            {"choices": [{"message": {"content": '{"ok": "not-a-boolean"}'}}]},
            {"choices": [{"message": {"content": '{"ok": true}'}}]},
        ]
    )
    requests = []

    def fake_post(url, data, timeout):
        requests.append((url, data, timeout))
        return next(responses)

    monkeypatch.setattr(LocalModelRunner, "_post", staticmethod(fake_post))
    config = {
        "app": {"json_repair_attempts": 1},
        "models": {"main": {"served_name": "test-local-model"}},
        "runtime": {
            "provider": "llama_cpp",
            "chat_base_url": "http://127.0.0.1:8080/v1",
            "enabled": True,
            "strict_json_schema": True,
            "temperature": 0,
        },
    }
    runner = LocalModelRunner(config)
    monkeypatch.setattr(runner, "available", lambda: True)
    schema = {
        "type": "object",
        "required": ["ok"],
        "properties": {"ok": {"type": "boolean"}},
        "additionalProperties": False,
    }

    assert runner.chat_json("Return an ok flag", schema) == {"ok": True}
    assert len(requests) == 2
    assert requests[0][0] == "http://127.0.0.1:8080/v1/chat/completions"
    assert requests[1][1]["messages"][-1]["content"].startswith("Repair the previous response.")
    assert requests[0][1]["response_format"]["type"] == "json_schema"


def test_full_export_is_json_safe_and_marks_vector_blob_encoding(core):
    exported = core.export_everything()
    json.dumps(exported)
    vector_row = exported["tables"]["vectors"][0]
    assert vector_row["vector"]["encoding"] == "base64"
    assert vector_row["vector"]["data"]


def test_live_query_signals_active_background_generation_for_preemption(core):
    core._cancel_event.clear()
    core._active_job = "job-under-generation"
    core.query("Where are the house keys now?", now="2026-12-12T12:00:00+00:00")
    assert core._cancel_event.is_set()
    core._active_job = None
    core._cancel_event.clear()


def test_model_transport_failure_is_not_retried_as_json_repair(monkeypatch):
    calls = []

    def fail_post(url, data, timeout):
        calls.append(url)
        from memory_core.model_runner import ModelUnavailable
        raise ModelUnavailable("timeout")

    monkeypatch.setattr(LocalModelRunner, "_post", staticmethod(fail_post))
    config = {
        "app": {"json_repair_attempts": 1},
        "models": {"main": {"served_name": "test-local-model"}},
        "runtime": {"provider": "llama_cpp", "chat_base_url": "http://127.0.0.1:8080/v1", "enabled": True},
    }
    runner = LocalModelRunner(config)
    monkeypatch.setattr(runner, "available", lambda: True)

    from memory_core.model_runner import ModelUnavailable
    with pytest.raises(ModelUnavailable, match="timeout"):
        runner.chat_json("Return a frame", {"type": "object"})
    assert len(calls) == 1
    assert calls[0] == "http://127.0.0.1:8080/v1/chat/completions"


def test_spoken_response_is_at_most_two_short_sentences():
    from memory_core.core import _simple_spoken

    claims = [
        {"text": "Ami said the keys were in the hall drawer before she moved them to her coat pocket beside the blue scarf.", "kind": "said"},
        {"text": "Nik said he washed the car and added a pine freshener after the meeting at the cafe.", "kind": "said"},
    ]
    spoken = _simple_spoken(claims)
    sentences = re.split(r"(?<=[.!?…])\s+", spoken.strip())
    assert len(sentences) <= 2
    assert all(len(sentence.split()) <= 18 for sentence in sentences)


def test_benchmark_grades_maesm_and_baseline_abstention_fields_separately(core):
    from benchmarks.run_benchmark import grade

    question = {"id": "q-test", "category": "no_answer", "expected_sources": [], "expected_contains": [], "must_abstain": True}
    maesm = grade(core, question, "maesm_lite", {"answer": "I don't know.", "claims": [], "abstained": True}, [], None)
    baseline = grade(core, question, "vector_plus_local_llm", {"answer": "I don't know.", "claims": [], "abstain": True}, [], None)
    assert maesm["abstained"] and maesm["correct"]
    assert baseline["abstained"] and baseline["correct"]


def test_negative_extraction_utterance_index_does_not_bind_last_speaker(core):
    source_id = "seed-09"
    event_id = core.conn.execute("SELECT event_id FROM event_sources WHERE source_id=?", (source_id,)).fetchone()[0]
    utterances = core.conn.execute("SELECT * FROM utterances WHERE source_id=? ORDER BY utterance_time", (source_id,)).fetchall()
    core._persist_frame({
        "assertions": [{"subject": "Ami", "action": "reported", "object": "a test claim", "kind": "said",
                        "confidence": 1.0, "source_utterance_index": -1}],
    }, event_id, source_id, utterances)
    assertion = core.conn.execute("SELECT * FROM assertions WHERE source_id=? AND action='reported'", (source_id,)).fetchone()
    assert assertion is not None
    assert assertion["source_utterance_id"] is None
