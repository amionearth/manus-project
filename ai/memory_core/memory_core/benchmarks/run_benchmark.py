from __future__ import annotations

import argparse
import json
import os
import platform
import statistics
import sys
import threading
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from memory_core import MemoryCore
from memory_core.model_runner import ModelUnavailable
from memory_core.platform_metrics import named_process_memory_bytes, process_memory_bytes, total_system_ram_mib
from seed_data.generate import build_database

QUESTIONS = ROOT / "seed_data" / "questions.json"
ANSWER_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "required": ["answer", "abstain", "claims"],
    "properties": {
        "answer": {"type": "string"},
        "abstain": {"type": "boolean"},
        "claims": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["text", "source_ids"],
                "properties": {
                    "text": {"type": "string"},
                    "source_ids": {"type": "array", "items": {"type": "string"}, "minItems": 1},
                },
                "additionalProperties": False,
            },
        },
    },
    "additionalProperties": False,
}


class PeakRSS:
    """Sample this process and local llama-server RSS on Linux or Windows."""
    def __init__(self, interval: float = 0.2):
        self.interval = interval
        self.peak_bytes = 0
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    @staticmethod
    def _rss_bytes(pid: int) -> int:
        return process_memory_bytes(pid)

    def _current_total_bytes(self) -> int:
        return process_memory_bytes(os.getpid()) + named_process_memory_bytes("llama-server")

    def _sample(self) -> None:
        while not self._stop.wait(self.interval):
            self.peak_bytes = max(self.peak_bytes, self._current_total_bytes())

    def __enter__(self) -> "PeakRSS":
        self._thread = threading.Thread(target=self._sample, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2)
        self._sample_once()

    def _sample_once(self) -> None:
        self.peak_bytes = max(self.peak_bytes, self._current_total_bytes())


def source_ids_for_events(core: MemoryCore, event_ids: list[str]) -> list[str]:
    output: list[str] = []
    for event_id in event_ids:
        output.extend(r[0] for r in core.conn.execute("SELECT source_id FROM event_sources WHERE event_id=?", (event_id,)))
    return list(dict.fromkeys(output))


def event_context(core: MemoryCore, event_id: str) -> dict[str, Any]:
    event = core.get_event(event_id)
    return {
        "event_id": event_id,
        "event_time": event["event"]["event_time"],
        "summary": event["event"]["summary"],
        "sources": [
            {"source_id": source["source_id"], "source_file": source["file_path"], "timestamp": source["captured_at"]}
            for source in event["sources"]
        ],
        "utterances": [
            {"speaker": utterance["display_label"], "speaker_status": utterance["speaker_status"], "text": utterance["text"]}
            for utterance in event["utterances"]
        ],
        "assertions": [
            {"kind": assertion["kind"], "text": assertion["claim_text"], "source_id": assertion["source_id"]}
            for assertion in event["assertions"]
        ],
    }


def baseline_vector_llm(core: MemoryCore, question: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str], float, str | None]:
    started = time.perf_counter()
    try:
        vector_scores = core._vector_hits(question["question"])
        event_ids = [event_id for event_id, _ in sorted(vector_scores.items(), key=lambda row: row[1], reverse=True)[:5]]
        selected_sources = source_ids_for_events(core, event_ids)
        context = [event_context(core, event_id) for event_id in event_ids]
        prompt = (
            "Answer the question using only the retrieved records below. "
            "If the records support an answer, answer it and set abstain=false. "
            "Set abstain=true and say you do not know only when the records do not support an answer. "
            "Keep the fields consistent: a non-empty claims array requires abstain=false; abstain=true requires an uncertainty answer and an empty claims array. "
            "For every factual claim, include one or more source_ids from the records. "
            "Do not infer a person's identity from an uncertain or unknown speaker. "
            "For medicine-taking questions, only a camera/sensor observation can confirm a dose; "
            "otherwise abstain. Return the required JSON object.\n"
            f"Question: {question['question']}\n"
            f"Current time: {question.get('now', 'not provided')}\n"
            f"Retrieved records: {json.dumps(context, ensure_ascii=False)}"
        )
        answer = core.runner.chat_json(prompt, ANSWER_SCHEMA, role="main")
        return answer, selected_sources, (time.perf_counter() - started) * 1000, None
    except (ModelUnavailable, OSError, ValueError, KeyError) as exc:
        return None, [], (time.perf_counter() - started) * 1000, f"{type(exc).__name__}: {exc}"


def claim_source_ids(method: str, output: dict[str, Any] | None) -> list[str]:
    if not output:
        return []
    if method == "maesm_lite":
        return [claim.get("citation", {}).get("source_id") for claim in output.get("claims", []) if claim.get("citation", {}).get("source_id")]
    return [source_id for claim in output.get("claims", []) for source_id in claim.get("source_ids", [])]


def has_wrong_person(core: MemoryCore, question: dict[str, Any], citations: list[str]) -> bool:
    expected_person = question.get("speaker_id")
    if not expected_person:
        return False
    for source_id in citations:
        rows = core.conn.execute("SELECT person_id,speaker_status FROM utterances WHERE source_id=?", (source_id,)).fetchall()
        identified = {row["person_id"] for row in rows if row["speaker_status"] == "identified" and row["person_id"]}
        if expected_person not in identified:
            return True
    return False


def grade(core: MemoryCore, question: dict[str, Any], method: str, answer_obj: dict[str, Any] | None,
          selected_sources: list[str], error: str | None, top5_sources: list[str] | None = None) -> dict[str, Any]:
    answer_text = "" if not answer_obj else str(answer_obj.get("answer", ""))
    if not answer_obj:
        abstained = True
    elif method == "maesm_lite":
        abstained = bool(answer_obj.get("abstained", False))
    else:
        abstained = bool(answer_obj.get("abstain", False))
    citations = claim_source_ids(method, answer_obj)
    expected = question.get("expected_sources", [])
    recall_pool = top5_sources if top5_sources is not None else selected_sources
    found_expected = set(expected) & set(recall_pool)
    evidence_recall = len(found_expected) / len(expected) if expected else None
    if error:
        correct = False
    elif question.get("must_abstain"):
        correct = abstained
    else:
        correct = not abstained and all(value.casefold() in answer_text.casefold() for value in question.get("expected_contains", []))
    # Operational hallucination proxy: factual claim without a source citation,
    # or citation to a source not present in this method's retrieved top five.
    if method == "maesm_lite":
        claims = (answer_obj or {}).get("claims", [])
        bad_claims = sum(not c.get("citation", {}).get("source_id") or c.get("citation", {}).get("source_id") not in selected_sources for c in claims)
    else:
        claims = (answer_obj or {}).get("claims", [])
        bad_claims = sum(not c.get("source_ids") or any(s not in selected_sources for s in c.get("source_ids", [])) for c in claims)
    if answer_text.strip() and not abstained and not claims:
        bad_claims += 1
    return {
        "id": question["id"],
        "category": question["category"],
        "answer": answer_text,
        "abstained": abstained,
        "correct": bool(correct),
        "expected_sources": expected,
        "retrieved_sources": selected_sources,
        "top5_sources": recall_pool,
        "retrieved_expected_sources": sorted(found_expected),
        "evidence_recall_at5": evidence_recall,
        "hallucinated_claims": int(bad_claims),
        "wrong_person_error": bool(has_wrong_person(core, question, citations)),
        "error": error,
    }


def summarize(records: list[dict[str, Any]], latency_ms: list[float], peak_ram_mib: float) -> dict[str, Any]:
    def metrics(rows: list[dict[str, Any]], latencies: list[float]) -> dict[str, Any]:
        recall_values = [r["evidence_recall_at5"] for r in rows if r["evidence_recall_at5"] is not None]
        return {
            "questions": len(rows),
            "evidence_recall_at5": round(statistics.mean(recall_values), 4) if recall_values else None,
            "answer_correct": sum(r["correct"] for r in rows),
            "answer_accuracy": round(sum(r["correct"] for r in rows) / len(rows), 4) if rows else None,
            "hallucinated_claims": sum(r["hallucinated_claims"] for r in rows),
            "wrong_person_errors": sum(r["wrong_person_error"] for r in rows),
            "abstain_correct": sum(not r.get("error") and r["abstained"] == r["_must_abstain"] for r in rows),
            "abstain_accuracy": round(sum(not r.get("error") and r["abstained"] == r["_must_abstain"] for r in rows) / len(rows), 4) if rows else None,
            "latency_ms_mean": round(statistics.mean(latencies), 2) if latencies else None,
            "latency_ms_p50": round(statistics.median(latencies), 2) if latencies else None,
            "latency_ms_p95": round(sorted(latencies)[min(len(latencies) - 1, int(0.95 * len(latencies)))], 2) if latencies else None,
            "peak_ram_mib": round(peak_ram_mib, 2),
        }

    categories: dict[str, Any] = {}
    for category in sorted({r["category"] for r in records}):
        category_rows = [r for r in records if r["category"] == category]
        categories[category] = metrics(category_rows, [float(r["latency_ms"]) for r in category_rows])
    return {"overall": metrics(records, latency_ms), "by_category": categories, "per_question": records}


def run(config_path: Path, output_path: Path) -> dict[str, Any]:
    questions = json.loads(QUESTIONS.read_text(encoding="utf-8"))
    with TemporaryDirectory(prefix="memory-core-bench-") as temp:
        core, _ = build_database(config_path, Path(temp) / "seed")
        try:
            core.runner.enabled = True
            core.runner.timeout = max(core.runner.timeout, 120.0)
            core.config.setdefault("runtime", {})["enable_extraction"] = False
            core.rebuild_indexes()
            embedding_ready = core.runner.embedding_available()
            chat_ready = core.runner.available()
            if not chat_ready:
                raise RuntimeError("Local chat model endpoint is not ready; start the configured loopback llama.cpp server.")
            if not embedding_ready:
                raise RuntimeError("Local embedding endpoint is not ready; start the configured loopback embedding server.")
            # Warm both local services outside recorded per-question latency.
            core.runner.embed("The keys are beside the door.", purpose="query")
            core.runner.chat_json("Return a small query frame for: Where are my keys?", core.query_schema, role="main")
            methods: dict[str, Any] = {}
            with PeakRSS() as memory:
                maesms: list[dict[str, Any]] = []
                maes_latencies: list[float] = []
                for q in questions:
                    start = time.perf_counter()
                    try:
                        result = core.query(q["question"], q.get("now"))["detail"]
                        output = result
                        error = None
                        selected = source_ids_for_events(core, result["retrieved_event_ids"])
                        top5 = source_ids_for_events(core, result.get("ranked_event_ids", result["retrieved_event_ids"]))
                    except Exception as exc:  # record and continue; never silently drop a question
                        output, selected, top5, error = None, [], [], f"{type(exc).__name__}: {exc}"
                    elapsed = (time.perf_counter() - start) * 1000
                    maes_latencies.append(elapsed)
                    row = grade(core, q, "maesm_lite", output, selected, error, top5_sources=top5)
                    row["_must_abstain"] = bool(q.get("must_abstain"))
                    row["latency_ms"] = round(elapsed, 2)
                    maesms.append(row)
                methods["maesm_lite"] = summarize(maesms, maes_latencies, 0)

                baseline_rows: list[dict[str, Any]] = []
                baseline_latencies: list[float] = []
                for q in questions:
                    output, selected, elapsed, error = baseline_vector_llm(core, q)
                    baseline_latencies.append(elapsed)
                    row = grade(core, q, "vector_plus_local_llm", output, selected, error, top5_sources=selected)
                    row["_must_abstain"] = bool(q.get("must_abstain"))
                    row["latency_ms"] = round(elapsed, 2)
                    baseline_rows.append(row)
                # RAM sampling covers both methods, so use the shared measured peak.
                methods["vector_plus_local_llm"] = summarize(baseline_rows, baseline_latencies, 0)
            peak = memory.peak_bytes / (1024 * 1024)
            for value in methods.values():
                value["overall"]["peak_ram_mib"] = round(peak, 2)
                for category in value["by_category"].values():
                    category["peak_ram_mib"] = round(peak, 2)
                for record in value["per_question"]:
                    record.pop("_must_abstain", None)
            result = {
                "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "environment": {
                    "platform": platform.platform(), "architecture": platform.machine(),
                    "logical_cpus": os.cpu_count(), "python": platform.python_version(),
                    "ram_total_mib": _total_ram_mib(), "peak_sampled_ram_mib": round(peak, 2),
                    "ram_method": (
                        "200 ms GetProcessMemoryInfo samples summed for this benchmark process and processes named llama-server"
                        if os.name == "nt" else
                        "200 ms /proc VmRSS samples summed for this benchmark process and processes named llama-server"
                    ),
                    "main_model": core.config["models"]["main"]["hf_id"],
                    "embedding_model": core.config["models"]["embeddings"]["hf_id"],
                    "request_timeout_seconds": core.runner.timeout,
                    "vectors": [dict(r) for r in core.conn.execute("SELECT model_key,dimensions,count(*) AS rows FROM vectors GROUP BY model_key,dimensions")],
                    "question_count": len(questions), "seed_count": core.conn.execute("SELECT count(*) FROM raw_items").fetchone()[0],
                },
                "methods": methods,
                "metric_notes": {
                    "evidence_recall_at5": "Mean fraction of each question's annotated expected source IDs found within that method's five retrieved events; questions with no expected evidence are excluded.",
                    "answer_accuracy": "Exact expected-string checks for answerable questions, and required abstention for unanswerable questions.",
                    "hallucinated_claims": "Operational provenance proxy: a claim with no citation, a citation outside the retrieved evidence set, or a non-abstaining answer with no structured claims. The MAESM-lite evidence set also includes direct state-history records; the baseline set is its five vector-ranked events. This is not a semantic entailment judge.",
                    "wrong_person_errors": "For questions with speaker_id, a cited source lacking any identified utterance from that person is counted. This is a source-level proxy, not claim-level diarization adjudication.",
                    "latency": "Wall-clock per query, including local embedding and local model request where used; both services were warmed before timing.",
                },
            }
            output_path.parent.mkdir(parents=True, exist_ok=True)
            output_path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            return result
        finally:
            core.close()


def _total_ram_mib() -> int | None:
    return total_system_ram_mib()


def main() -> None:
    parser = argparse.ArgumentParser(description="Compare constraint-aware memory retrieval with vector-only retrieval plus a local LLM.")
    parser.add_argument("--config", type=Path, default=ROOT / "config.yaml")
    parser.add_argument("--output", type=Path, default=ROOT / "reports" / "benchmark_results.json")
    args = parser.parse_args()
    result = run(args.config, args.output)
    print(json.dumps({name: values["overall"] for name, values in result["methods"].items()}, indent=2))
    print(f"Saved full per-question results to {args.output}")


if __name__ == "__main__":
    main()
