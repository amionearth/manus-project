# MODEL_BENCHMARK_REPORT

All numbers below were measured on this computer (Windows, CPU only) during this build.
Unmeasured values are marked — nothing is estimated and presented as measured.

Test audio: `voice-system\tests\audio\convo_ami_nik.wav` — 28.76 s, two speakers, English.
Test photo: `face_identifier\captures\capture_20261212_224003_620878.jpg`.

## 1. Voice pipeline — full run (archival path)

| Stage | Run A (integration test) | Run B (integration test, later) | Run C (live server demo) |
| --- | --- | --- | --- |
| Audio load | 3.88 s | — | — |
| VAD | 1.59 s (23.64 s speech) | — | — |
| Diarization (model load 33.3 s first time) | 63.65 s | — | — |
| STT (model load 2.1 s) | 15.13 s (85 words) | — | — |
| Embedding + matching | 1.84 s | 2.02 s | — |
| **Total process** | **86.09 s (RTF 2.99)** | **66.04 s (RTF 2.30)** | job completed, duration in server log |

Diarization output: **13 turns, 2 speakers (SPEAKER_00, SPEAKER_01)**. After merging into
utterances: **16 utterances**. Speaker identification: SPEAKER_00 → ami, score **0.576**,
14.5 s speech; SPEAKER_01 → nik, score **0.597**, 7.9 s speech (threshold 0.42).

Observations and mistakes:

- First-run model loading dominates the wall time (33 s for diarization). Subsequent runs
  reuse the cache.
- One systematic error in the STT text: "How was your week been?" (the speaker's wording is
  ambiguous; the model kept it). No speaker mislabeling was observed between turns.
- The pipeline is too slow for live use (≈2.3–3× real time), which is why COMEM routes live
  questions to a separate faster-whisper path instead of this pipeline.

## 2. Live STT path

faster-whisper `small` int8, beam 1: **NOT RUN** on a question in this session. Only the
model's availability and load path were verified (same model already loaded once for the
archival pipeline in 2.1 s).

## 3. Face pipeline

| Metric | Measured |
| --- | --- |
| Face detection on the sample capture | 1 face, bbox `[293.95, 179.1, 125.31, 165.82]` |
| Recognition result | `unknown`, confidence 0.0 — gallery empty at audit time |
| Model load + identify time | included in the face job; see server log — not separately instrumented |

Face identification of a *known* person is therefore **UNVERIFIED** until an enrollment
exists. This is a data prerequisite, not a model failure.

## 4. Memory retrieval (memory_core, hash-embedding fallback)

| Query | Measured latency | Result |
| --- | --- | --- |
| "What did we talk about?" (after the conversation was ingested) | ~2.02 s | "We talked about the garden and about the new fence." with citations |
| "When did Ami and Nik last talk?" | ~2.03 s | Same memory evidence, 2 citations |
| "Who won the Nobel prize in 2019?" | ~2.03 s | Abstained: "I couldn't find anything about that in your memories." |

No LFM chat/embedding server was running, so these answers are memory_core's template
answers over retrieved evidence — not LLM paraphrase.

## 5. Assistant routing

| Intent | Measured latency | Path |
| --- | --- | --- |
| "Who visited me today?" | ~0.01 s | SQL over `event_people` (rule-based) |
| Memory questions | ~2.0 s | `memory_core.query` |
| Reminder request | ~ms | deterministic parse + insert |

## 6. Test suite timings

| Suite | Time | Result |
| --- | --- | --- |
| Fast (unit + API) | 17.7 s | 37 passed |
| Full, including real models | 209 s | 40 passed |

## 7. Model replacement decisions

No model was replaced in this build. Per the build rules, a replacement requires a
benchmark on this machine; the only candidate (LFM endpoints for memory_core) was never
running, so there is nothing to compare yet. When the LFM servers are started, re-run
`tests/test_integration.py::test_memory_ingest_and_query` and compare answer quality and
latency before switching.
