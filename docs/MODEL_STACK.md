# Liquid AI model stack

This document describes the model layer required by the product specification
("LIQUID AI MODEL ARCHITECTURE"). It lists only facts that were verified
against the live Hugging Face Hub on 2026-12-13 (`scripts/model_audit.py`,
output in `reports/model_audit.json`).

## Verified catalogue

| Key | Hugging Face repo | Role | Runtime | Licence | Size on Hub | Required |
|---|---|---|---|---|---|---|
| brain | LiquidAI/LFM2.5-1.2B-Instruct | Main brain | transformers | Liquid custom ("other") | 2,237 MB | yes |
| vision_small | LiquidAI/LFM2.5-VL-450M | Background photo captions | transformers | Liquid custom | 860 MB | yes |
| vision_large | LiquidAI/LFM2.5-VL-1.6B | Live "what is this?" | transformers | Liquid custom | 3,050 MB | yes |
| vision_extract | LiquidAI/LFM2.5-VL-1.6B-Extract | Label/bill text extraction | transformers | Liquid custom | 3,180 MB | yes (kept disabled until downloaded) |
| embedding | LiquidAI/LFM2.5-Embedding-350M | Semantic memory index | transformers | Liquid custom | 681 MB | yes |
| transcript | LiquidAI/LFM2-2.6B-Transcript | Conversation summaries | transformers | Liquid custom | 4,905 MB | yes |
| pii | LiquidAI/LFM2.5-Encoder-350M-PII-Detector | PII detection | transformers | Liquid custom | 1,358 MB | yes |
| consolidation | LiquidAI/LFM2.5-8B-A1B | Idle consolidation (optional) | transformers | Liquid custom | 16,169 MB | no |
| alt_brain | LiquidAI/LFM3-1.7B | Alternative brain benchmark | transformers | Liquid custom | 3,315 MB | no |
| router | LiquidAI/d1-omni-600M | Decision routing (optional) | transformers | Liquid custom | 2,245 MB | no |
| audio | LiquidAI/LFM3-Audio-2B | Audio candidate (optional) | transformers | Liquid custom | 3,977 MB | no |

No repo is gated; all are public. The licence is reported by the model cards
as "other" (Liquid AI's own licence), which is why the Model Manager shows the
licence before every download and stores the licence file next to the weights.

Excluded by design (per the specification): LFM2.5-24B-A2B, LFM2.5-ColBERT-350M,
Japanese-specific, math, longevity and deprecated models.

## Runtime choice

- **Transformers** is the active runtime: the installed environment has
  `transformers 5.27.1`, `torch 2.15.0+cpu`, `ctranslate2`, `onnxruntime`.
- **llama.cpp / GGUF** is supported by the manager (`LlamaCppBackend`) but is
  not active on this machine: there is no prebuilt Windows `llama-cpp-python`
  wheel for Python 3.12 and no MSVC compiler is installed. This is recorded as
  a limitation, not hidden.
- Quantization: on this machine the transformers backends run at **bfloat16 on
  CPU** (half the RAM footprint of float32, which matters with ~2.4 GB free).
  GGUF Q4_K_M/Q5_K_M variants exist in the Liquid repos and can be selected
  when a llama.cpp runtime is available.
- **transformers 5 compatibility shim**: Liquid's embedding and PII remote code
  was written for transformers 4.x and globally replaces LFM2's causal mask and
  short-conv forward when imported, and its short-conv forward rejects the
  `cache` keyword that transformers 5 passes. `backends.py` saves the original
  LFM2 functions after each such import, restores them immediately, re-applies
  the bidirectional patches (plus a `cache`-tolerant wrapper) only for the
  duration of `encode()` / PII `predict()`, and restores again afterwards.
  Without this isolation, loading the embedding or PII model silently breaks
  the brain's generation in the same process (observed: 80 tokens decoded to an
  empty string). This is now covered by the preemption benchmark.

## Model Manager

`comem/models/` implements the required components:

- **Registry** (`registry.py`): live availability, licence, revision and size;
  download with byte progress; installs into `%LOCALAPPDATA%\Cognimemory\models\<key>`;
  `model.json` metadata with licence and file list; delete and disk usage.
- **Hardware profiles** (`hardware.py`): CPU model, physical/logical cores,
  total/free RAM, free disk, GPU/VRAM via torch (and Windows fallback for the
  GPU name), and a `lightweight` / `desktop_gpu` profile with a maximum number
  of simultaneously loaded models.
- **Backends** (`backends.py`): transformers causal LM, image-text, embedding
  (masked mean pooling + L2 normalisation) and token classification; llama.cpp
  backend for GGUF when installed. Cancellation is checked during generation.
- **Manager** (`manager.py`): one inference thread; priority queue; load on
  demand; warm-up; LRU eviction under the profile limit; memory-pressure
  unloading (optional models first); RSS/VRAM measurement; per-model request
  count, last inference time, current task and last error; health checks that
  actually load and run the model.
- **Semantic index** (`index.py`): `memory_embeddings` table in the same SQLite
  database, cosine search over stored vectors.
- **Optional brain wrapper** (`assistant.py`): when
  `COGNIMEMORY_USE_LIQUID_BRAIN=1`, the Liquid brain rewrites an already
  evidence-grounded memory_core answer; it never answers when memory_core
  abstains, and a failure falls back to the grounded answer with the error
  recorded.

### Priority order (from the specification)

| Value | Priority |
|---|---|
| 0 | Live patient question |
| 1 | Live camera question |
| 2 | Urgent reminder / safety |
| 3 | Live family conversation |
| 4 | New capture preservation |
| 5 | Transcription and speaker identification |
| 6 | Photo understanding |
| 7 | Event construction and memory indexing |
| 8 | Memory consolidation and relationship analysis |
| 9 | Daily review and maintenance |

When an interactive request is submitted, the manager sets
`comem.jobs.BACKGROUND_PAUSED`, cancels a running background generation at its
next token, and loads the interactive model if needed. Background work resumes
only when no interactive request is queued. This is tested in
`tests/test_models.py::test_interactive_request_preempts_background`.

### Loading policy

- The main brain stays loaded when RAM allows; the embedding model is loaded
  only when semantic indexing or retrieval is requested.
- Large vision models and the transcript model load on demand and are evicted
  first (LRU) when the profile limit or memory pressure requires it.
- The 8B-A1B model is never loaded at startup and only fits on machines with
  enough free RAM (the manager refuses to load when the fit check fails).

## Model Manager page

The desktop app has a **Model Manager** page listing every model with:
name, role, installed state, installed size, runtime/quantisation, loaded
state, measured RAM, current task, last inference time and last error. It
also shows the detected hardware profile, the interactive queue depth, the
running priority and the process RSS. Downloads require an explicit
confirmation that shows size and licence; progress is reported in bytes.
Health checks load the model and run one real inference.

## Benchmarking

`scripts/model_benchmark.py` runs real tasks on real outputs and writes
`reports/model_benchmark.json` and `.md`:

- grounded memory QA (5 questions), abstention (2),
- JSON task extraction (3), Malayalam (1), Malayalam-English mixed (1),
- embedding retrieval@1 (2 queries),
- photo captioning (1 real photo),
- PII detection (4 expected entity types),
- interactive preemption while a background generation runs.

Measured values are stored per task and per model; failures are recorded with
their error. See `reports/model_benchmark.md` for the latest run.

### Latest measured run (2026-12-13, CPU-only, 557.8 s total)

| Task | Score | Time | Notes |
|---|---|---|---|
| Grounded English QA | **5/5** | 194 s | correct names, dates, numbers |
| Abstention | **2/2** | 55 s | says "I do not have that memory." |
| JSON task extraction | 1/3 | 82 s | valid JSON every time, but `person` is null for "Nik"/"Ami" |
| Malayalam QA | 0/1 | 46 s | answers "I do not have that memory." |
| Malayalam-English mixed | 0/1 | 81 s | garbled repetition |
| Embedding retrieval@1 | **2/2** | 21 s | correct item ranked first |
| Photo caption (real capture) | **1/1** | 41 s | accurate scene description |
| PII detection | **4/4** | 7 s | phone, national ID, address, person name |
| Interactive preemption | **1/1** | 30 s | background essay cancelled, answer correct |

Brain RAM measured 2,402.7 MB; cold load 15.4 s (warm loads vary with memory
pressure). Known weaknesses: JSON person extraction (1/3) and Malayalam
(0/1) — reported as measured, not hidden.

## Downloading models

```powershell
python scripts/model_audit.py                     # availability/licence table
python scripts/model_download.py brain embedding pii vision_small
python scripts/model_benchmark.py                 # real measurements
```

Or use the **Model Manager** page in the desktop app. Weights are never
bundled in the installer (the specification forbids it); they are stored per
user and survive upgrades/uninstalls like the rest of `%LOCALAPPDATA%`.
