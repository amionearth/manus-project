# memory_core

`memory_core` is a local-first episodic memory module for an offline dementia aid. It stores raw input references and contract payloads in SQLite, derives events and assertions with source citations, retrieves evidence across lexical, entity, time, and vector channels, and can abstain when it lacks support. It does not identify faces, label speakers, interpret photos, or issue reminders; those are separate modules connected through JSON contracts.

This is a prototype, not a clinical product. The bundled people and events are synthetic. Caregivers must verify consequential information, especially medication records.

## What is included

- Python package with SQLite/FTS5, local vector storage, event ingestion, state history, evidence citations, export, deletion, and a small FastAPI service.
- JSON Schema contracts in `contracts/` for voice-labeler, face-identifier, photo-understanding, audio-classification, text-message, extraction-frame, and query-frame payloads.
- Forty synthetic input records over a 60-day period and 32 annotated questions under `seed_data/`.
- A one-command test suite: `python3 -m pytest -q`.
- Paired chat-model and retrieval-baseline benchmark runners under `benchmarks/`.
- Local launch, demo-seed, and query helpers under `scripts/`.
- Local Liquid AI model/runtime source notes under `reports/`.

The core runs without neural models by using local hash-based vector fallback and rule-based extraction. That fallback is not a neural embedding and is not equivalent to the configured LFM embedding model.

## Requirements

The ZIP includes the project, tests, fixtures, reports, licenses, a Windows x64 CPU llama.cpp runtime archive, and the tested Linux ARM64 runtime with its offline Python wheelhouse. It contains no GGUF model weights.

Windows setup requires Windows 10/11 x64, PowerShell 5.1 or newer, Python 3.12 with the `py.exe` launcher, and `curl.exe`. If Python is missing, install it with winget:

```powershell
winget install --exact --id Python.Python.3.12
```

The installer gets Python dependencies from PyPI and downloads the chat and embedding weights from Liquid AI’s official Hugging Face repositories. The two model downloads total about 960 MB. Setup needs an internet connection; inference runs locally afterward.

For Linux ARM64, the shell installer uses the included Python wheelhouse and llama.cpp runtime. Other operating systems and CPU architectures need a compatible local `llama-server` and Python dependencies. The benchmark scripts now read process and system memory on both Linux and Windows. See [`reports/model_support.md`](reports/model_support.md) and [`reports/runtime_sources.md`](reports/runtime_sources.md) for source details.

The transcript and night-linker model IDs are configuration placeholders; those pipelines are not integrated. Face, speaker-labeling, audio-classification, and photo-understanding services are separate modules and are not included. The installer downloads the LFM2.5 chat and embedding models under Liquid AI’s LFM Open License v1.0. Read [`licenses/THIRD_PARTY_NOTICES.md`](licenses/THIRD_PARTY_NOTICES.md) and the included license copies. Commercial use by a legal entity with annual revenue of USD 10 million or more requires a separate license under Liquid AI’s [LFM license terms](https://www.liquid.ai/lfm-license). The LFM3 comparison model is not downloaded by the installer.

The Python suite passes in the Linux sandbox. The PowerShell scripts have not been executed on a native Windows host. Sandbox benchmarks do not predict performance on a fixed 14 GB laptop, so rerun them on the target device.

## Install and run on Windows

Extract the ZIP, open PowerShell in the `memory_core` folder, and run the installer. It creates `.venv`, installs Python dependencies, runs the tests, extracts the bundled Windows CPU runtime, then downloads and verifies the two GGUF files.

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\install_local_ai.ps1
```

Start the local models and API:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\run_local.ps1
```

The launcher uses loopback model endpoints and CPU inference. On first run it creates a demo SQLite database from the synthetic records and builds local neural embeddings. It preserves an existing database. The API listens at `http://127.0.0.1:8765`; chat and embedding services use ports 8080 and 8081. Press Ctrl+C to stop them.

In a second PowerShell window, run a query:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\query_local.ps1 "Where are my house keys now?"
```

The ZIP includes `CHECKSUMS.sha256` for the bundled runtime and wheels. The installer verifies downloaded model files against `models/DOWNLOAD_SHA256SUMS`. To reset the demo, stop the services and remove `data\memory_core.sqlite3`. Logs are in `logs\`.

## Install and run on Linux ARM64

```bash
./scripts/install_local_ai.sh
./scripts/run_local.sh
```

The local query command is `.venv/bin/python scripts/query_local.py "Where are my house keys now?"`. The bundled wheelhouse and runtime are specific to Linux ARM64 and Python 3.12.

## API routes

The API accepts JSON contract payloads and returns JSON. FastAPI’s interactive documentation is disabled in this prototype.

| Method and route | Purpose |
|---|---|
| `GET /health` | SQLite path and queued-job count |
| `POST /ingest/voice` | Ingest a voice-labeler contract |
| `POST /ingest/face` | Ingest a face-identifier contract |
| `POST /ingest/photo` | Ingest a photo-understanding contract |
| `POST /ingest/audio_class` | Ingest an audio-classification contract |
| `POST /ingest/text` | Ingest a text-message contract |
| `POST /query` | Return a cited `detail` package and short `spoken` response |
| `GET /events/{event_id}` | Read an event, source references, utterances, assertions, and states |
| `GET /daily-summary/{YYYY-MM-DD}` | Read event summaries for a day |
| `POST /background/run` | Run queued ingestion steps for a time budget |
| `POST /background/cancel` | Request cooperative cancellation |
| `DELETE /people/{person_id}` | Remove derived records involving a person and retain raw inputs |
| `DELETE /sources/{source_id}` | Delete a source and rebuild derived records from surviving inputs |
| `POST /indexes/rebuild` | Rebuild FTS5 and vector indexes |
| `GET /export` | Export database tables as JSON |

Python callers can use `MemoryCore` methods with the same names: `ingest_voice`, `ingest_face`, `ingest_photo`, `ingest_audio_class`, `ingest_text`, `query`, `get_event`, `daily_summary`, `run_background`, `cancel_background`, `delete_person`, `delete_source`, `rebuild_indexes`, and `export_everything`.

## Evidence and retrieval

Raw text is kept in `raw_items`; audio and image paths are stored as references and are not rewritten. Derived event, utterance, assertion, state, link, and vector rows point back to source IDs and timestamps. Assertions and states retain an `observed`, `said`, or `inferred` label. Uncertain and unknown speakers are not assigned to identified people.

Retrieval combines FTS5, keyword roles, identified people, local vectors, event time, and configured weights. Explicit speaker and time filters are enforced as hard constraints. State answers preserve historical intervals and cite the source that supplied each state. Medication-taking answers accept only `observed` assertions; a reported or inferred event does not confirm a dose. Unsupported questions return an abstention.

## Seed data and benchmarks

The 40 contract-valid synthetic payloads and their manifest are included in `seed_data/fixtures/`. Regenerate just those JSON files with:

```bash
python3 seed_data/generate.py --inputs-only --output seed_data/fixtures
```

Generate the payloads together with a deterministic demo database with:

```bash
python3 seed_data/generate.py --output seed_data/generated
```

Run the paired local chat JSON/latency test with:

```bash
.venv/bin/python benchmarks/model_json_bench.py
```

The previously measured results are included. Rerunning this comparison also requires the optional LFM3 GGUF, which the installer does not download; its repository and filename are in [`reports/runtime_sources.md`](reports/runtime_sources.md).

Run the 32-question retrieval comparison against vector-only retrieval plus a local LLM with:

```bash
.venv/bin/python benchmarks/run_benchmark.py --output reports/benchmark_results.json
```

Both local services must be healthy before the retrieval comparison begins. Benchmark metrics are operational proxies. The report describes the exact definitions, device, model quantization, latency, and measured peak resident memory. The seed questions are synthetic and do not establish clinical performance.

The measured results are in the [retrieval benchmark report](reports/benchmark_report.md), with per-question data in [raw JSON](reports/benchmark_results.json). The paired chat-model comparison is in [model JSON benchmark](reports/model_json_benchmark.json).

## Configuration

`config.yaml` contains the configurable Hugging Face IDs, GGUF repository and file names, served model names, loopback endpoints, request timeouts, schema-generation settings, embedding prefixes, event window, retrieval weights, synonym mappings, and scheduler priorities. The model adapter accepts llama.cpp-compatible OpenAI endpoints and an Ollama option. Chat JSON is validated against the contract schema and retried once with a repair prompt when validation fails.

## Known weaknesses

See [`reports/known_weaknesses.md`](reports/known_weaknesses.md) for implementation gaps, benchmark limits, and runtime constraints. In particular, cancellation is cooperative rather than an in-flight llama.cpp interrupt, and automated link confirmation and nightly consolidation are not yet production-ready.
