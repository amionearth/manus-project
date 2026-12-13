from __future__ import annotations

import argparse
import copy
import json
import logging
import os
import statistics
import subprocess
import sys
import time
from pathlib import Path
from typing import Any
from urllib.error import URLError
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from memory_core.platform_metrics import process_memory_bytes
from memory_core.model_runner import LocalModelRunner, load_config

QUESTION_IDS = {"q01", "q02", "q06", "q09", "q13", "q15", "q18", "q25", "q28", "q32"}


class RepairCounter(logging.Handler):
    def __init__(self) -> None:
        super().__init__(logging.WARNING)
        self.invalid_attempts = 0

    def emit(self, record: logging.LogRecord) -> None:
        if record.msg == "model_json_invalid":
            self.invalid_attempts += 1


def rss_mib(pid: int) -> float:
    return process_memory_bytes(pid, peak=True) / (1024 * 1024)


def wait_ready(base_url: str, process: subprocess.Popen[Any], timeout: float = 240) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"llama-server exited with code {process.returncode}")
        try:
            with urlopen(base_url.removesuffix("/v1") + "/health", timeout=2) as response:
                if response.status == 200:
                    return
        except (URLError, TimeoutError, OSError):
            pass
        time.sleep(1)
    process.terminate()
    raise TimeoutError(f"llama-server did not become ready at {base_url}")


def run_model(label: str, model_id: str, model_path: Path, server_binary: Path, port: int,
              schema: dict[str, Any], prompts: list[dict[str, Any]], config: dict[str, Any],
              threads: int, context: int) -> dict[str, Any]:
    if not model_path.is_file():
        raise FileNotFoundError(f"Model file not found: {model_path}")
    base_url = f"http://127.0.0.1:{port}/v1"
    log_path = ROOT / "reports" / f"{label.replace('.', '_').replace('-', '_')}_server.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    lib_dir = server_binary.parent
    if os.name != "nt":
        env["LD_LIBRARY_PATH"] = str(lib_dir) + (":" + env["LD_LIBRARY_PATH"] if env.get("LD_LIBRARY_PATH") else "")
    with log_path.open("wb") as log_file:
        process = subprocess.Popen([
            str(server_binary), "-m", str(model_path), "--host", "127.0.0.1", "--port", str(port),
            "--ctx-size", str(context), "--threads", str(threads), "--threads-batch", str(threads),
            "--parallel", "1", "--alias", model_id, "--no-webui",
        ], stdout=log_file, stderr=subprocess.STDOUT, env=env)
        try:
            wait_ready(base_url, process)
            local = copy.deepcopy(config)
            local.setdefault("runtime", {})["chat_base_url"] = base_url
            local["runtime"]["enabled"] = True
            local["runtime"]["timeout_seconds"] = max(float(local["runtime"].get("timeout_seconds", 15)), 120.0)
            local["models"]["main"]["served_name"] = model_id
            runner = LocalModelRunner(local)
            # Warm-up is intentionally excluded from timing and validity denominator.
            warmup_error = None
            try:
                runner.chat_json("Return a query frame for: Where are my keys?", schema, role="main")
            except Exception as exc:
                warmup_error = f"{type(exc).__name__}: {exc}"
                logging.getLogger(__name__).warning("model_warmup_failed model=%s error=%s", model_id, warmup_error)
            counter = RepairCounter()
            logging.getLogger("memory_core.models").addHandler(counter)
            latencies: list[float] = []
            successes = 0
            valid_first_attempt = 0
            successful_repairs = 0
            failures: list[dict[str, str]] = []
            max_rss = rss_mib(process.pid)
            for item in prompts:
                started = time.perf_counter()
                invalid_before = counter.invalid_attempts
                try:
                    runner.chat_json(item["prompt"], schema, role="main")
                    successes += 1
                    if counter.invalid_attempts == invalid_before:
                        valid_first_attempt += 1
                    else:
                        successful_repairs += 1
                except Exception as exc:
                    failures.append({"id": item["id"], "error": f"{type(exc).__name__}: {exc}"})
                latencies.append((time.perf_counter() - started) * 1000)
                max_rss = max(max_rss, rss_mib(process.pid))
            logging.getLogger("memory_core.models").removeHandler(counter)
            ordered = sorted(latencies)
            return {
                "model": model_id,
                "quantization": "Q4_K_M",
                "prompts": len(prompts),
                "schema_valid_after_one_repair": successes,
                "schema_validity_after_repair": round(successes / len(prompts), 4) if prompts else None,
                "valid_on_first_attempt": valid_first_attempt,
                "successful_repairs_after_first_attempt": successful_repairs,
                "json_or_schema_invalid_attempts": counter.invalid_attempts,
                "mean_latency_ms": round(statistics.mean(latencies), 2) if latencies else None,
                "p50_latency_ms": round(statistics.median(latencies), 2) if latencies else None,
                "p95_latency_ms": round(ordered[min(len(ordered) - 1, int(0.95 * len(ordered)))], 2) if ordered else None,
                "peak_model_process_rss_mib": round(max_rss, 2),
                "request_timeout_seconds": runner.timeout,
                "warmup_error": warmup_error,
                "failures": failures,
                "server_log": str(log_path),
            }
        finally:
            process.terminate()
            try:
                process.wait(timeout=20)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)


def main() -> None:
    parser = argparse.ArgumentParser(description="Measure LFM2.5 and LFM3 JSON validity and CPU latency with the same constrained prompts.")
    parser.add_argument("--config", type=Path, default=ROOT / "config.yaml")
    default_server = ROOT / "vendor" / "llama.cpp" / "windows-cpu-x64" / "llama-server.exe" if os.name == "nt" else ROOT / "vendor" / "llama.cpp" / "build" / "bin" / "llama-server"
    parser.add_argument("--server-binary", type=Path, default=default_server)
    parser.add_argument("--main-file", type=Path, default=ROOT / "models" / "lfm25" / "LFM2.5-1.2B-Instruct-Q4_K_M.gguf")
    parser.add_argument("--comparison-file", type=Path, default=ROOT / "models" / "lfm3" / "LFM3-1.7B-Q4_K_M.gguf")
    parser.add_argument("--port", type=int, default=8090)
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--context", type=int, default=2048)
    parser.add_argument("--output", type=Path, default=ROOT / "reports" / "model_json_benchmark.json")
    args = parser.parse_args()
    config = load_config(args.config)
    schema = json.loads((ROOT / "contracts" / "query_frame.schema.json").read_text(encoding="utf-8"))
    questions = json.loads((ROOT / "seed_data" / "questions.json").read_text(encoding="utf-8"))
    prompts = [
        {"id": q["id"], "prompt": "Parse this memory question into the query frame. Preserve only constraints explicit in the question. Do not resolve relative dates; return their phrase verbatim. Do not invent a speaker identity.\nQuestion: " + q["question"] + "\nCurrent time: " + q.get("now", "2026-12-12T12:00:00+00:00")}
        for q in questions if q["id"] in QUESTION_IDS
    ]
    models = [
        ("lfm25", config["models"]["main"]["hf_id"], args.main_file),
        ("lfm3", config["models"]["comparison"]["hf_id"], args.comparison_file),
    ]
    results = []
    for offset, (label, model_id, model_path) in enumerate(models):
        results.append(run_model(label, model_id, model_path, args.server_binary, args.port + offset, schema, prompts, config, args.threads, args.context))
    report = {
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "runtime": "llama.cpp llama-server, loopback CPU-only, Q4_K_M, no GPU layers",
        "hardware": {"architecture": __import__("platform").machine(), "logical_cpus": os.cpu_count()},
        "prompt_ids": [p["id"] for p in prompts],
        "results": results,
        "selection_rule": "Prefer valid structured outputs after the configured one repair retry; compare median per-frame latency next. A tie favors the smaller main model for lower expected laptop memory use.",
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
