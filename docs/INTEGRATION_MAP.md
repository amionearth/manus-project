# INTEGRATION_MAP

How the four modules are wired into COMEM, and which COMEM file owns each seam.

```
                 phone / caregiver UI / CLI
                            │  POST /api/capture (device key)  or  session token
                            ▼
┌─────────────────────────────────────────────────────────────────────┐
│ comem/capture.py  CaptureGateway                                    │
│  • validates modality + ISO timestamp with offset                   │
│  • enforces media root containment, size limit, extension allowlist │
│  • SHA-256 → duplicate returns the original source/event            │
│  • writes bytes to data/media/YYYY/MM/DD/ then INSERT captures      │
│  • attach_to_event(): parsed-instant window (default 10 min)        │
│  • enqueue jobs: audio→voice.process, photo→face.process (P4)       │
└───────────────┬───────────────────────────────┬─────────────────────┘
                │                               │
                ▼                               ▼
┌───────────────────────────────┐   ┌───────────────────────────────┐
│ comem/workers.py              │   │ comem/workers.py              │
│  _voice_process               │   │  _face_process                │
│  → adapters/voice.py          │   │  → adapters/face.py           │
│    VoiceLabeler.process_audio │   │    FaceIdentifier.identify    │
│  → canonical mapping          │   │  → face_sightings             │
│  → utterances + event_people  │   │  → event_people               │
│  → commitments (P5)           │   │                               │
│  → _summarize_event           │   │                               │
│  → adapters/memory.ingest_voice│  │                               │
└───────────────┬───────────────┘   └───────────────────────────────┘
                ▼
┌─────────────────────────────────────────────────────────────────────┐
│ comem/adapters/memory.py → MemoryCore.ingest_voice / query          │
│ memory.background job → MemoryCore.run_background(2 s budget)       │
└─────────────────────────────────────────────────────────────────────┘
```

## Seam-by-seam

| Seam | File | Contract |
| --- | --- | --- |
| Voice module ↔ COMEM | `comem/adapters/voice.py` | Lazy import of `VoiceLabeler`, configured by `modules.voice_labeler.config`; returns `{speakers[], utterances[]}` |
| Voice IDs ↔ people | `comem/workers.py::_store_voice_result`, `comem/registry.py` | `identity_links(module='voice', external_id='p_ami')`; candidate unless confirmed |
| Face module ↔ COMEM | `comem/adapters/face.py` | `FaceIdentifier(config).identify(path)`; bbox/status/confidence stored in `face_sightings` |
| Face IDs ↔ people | `comem/workers.py::_face_process` | `identity_links(module='face', external_id=...)`; unknown faces stay `person_id NULL` |
| Memory module ↔ COMEM | `comem/adapters/memory.py` | `ingest_voice({source_id, audio_path, captured_at, utterances[]})`, `query(q)`, `run_background(budget)` |
| Memory events ↔ COMEM events | `events.memory_event_id` | Returned by `ingest_voice`; used for citations of type `memory_event` |
| Scheduler ↔ all workers | `comem/jobs.py` | P0 live, P2 due reminders, P4 media, P5 memory construction; leases, heartbeat, checkpoints, retries |
| Live question ↔ background | `jobs.LIVE` (RLock) | Workers and the reminder thread check `LIVE.active` before starting new inference |
| Commitments ↔ reminders | `comem/reminders.py` | `extract_commitment()` + deterministic `parse_due()`; medical guardrail for `created_by='auto'` |
| Family messages ↔ evidence | `comem/api.py::post_message` | Message → text source (modality `text`) → same event window as captures; also scanned for commitments |
| Auth ↔ every route | `comem/family.py`, `comem/api.py` | Bearer token or `comem_token` cookie; role permissions checked per route |
| Evidence ↔ browser | `/api/media/{source_id}` | Authenticated file response; cookie makes `<audio>`/`<img>` work without custom headers |
| Share links ↔ evidence | `comem/family.py` | Hashed token, expiry, max uses, optional single-source media |

## What was intentionally *not* reused

- **`phone-test-lab` WebRTC stack**: too coupled to iOS for v1; replaced by a plain,
  authenticated multipart capture endpoint that any client can use.
- **`memory_core` chat model**: not running; COMEM never calls a non-loopback endpoint and
  never pretends an LLM answered. Retrieval still comes from `memory_core`.
- **`voice-system`'s transcript JSON as the source of truth**: COMEM stores its own
  utterances (with canonical person IDs) so a caregiver rename never requires re-running the
  pipeline; the module's JSON remains an export artifact.
