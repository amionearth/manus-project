# TEST_REPORT

Date: 2026-12-13. Every result below comes from an actual execution in this session.
Nothing is simulated. Test audio/photo are the real files listed in MODEL_BENCHMARK_REPORT.

## Final results

| Command | Result |
| --- | --- |
| `python -m pytest tests/test_core.py tests/test_api.py -q` | **38 passed** in 21.81 s |
| `$env:RUN_SLOW="1"; python -m pytest -q` | **42 passed** in 177.21 s (final run, 2026-12-13 01:35) |
| `python -m pytest tests/test_core.py tests/test_api.py tests/test_desktop.py -q` | **48 passed** in 29.50 s (desktop pass, 2026-12-13 05:09) |
| Frozen exe + installer cycle | see `DESKTOP_TEST_REPORT.md` (install, uninstall, reinstall, data preserved) |

The suite: 24 core, 14 API, 10 desktop, 3 real-model integration, 1 full-stack demo.

## Acceptance cases

| # | Case | How it was tested | Result |
| --- | --- | --- | --- |
| 1 | Capture is durable and de-duplicated | `test_capture_envelope_and_duplicate`; live demo re-upload of the same WAV returned `duplicate_of=src_…` | PASS |
| 2 | Naive timestamps rejected | core + API tests (HTTP 400) | PASS |
| 3 | Media path containment / extension allowlist | `test_media_path_containment`, `test_capture_rejects_unsafe_extension` | PASS |
| 4 | Event grouping across captures | photo joined the audio event in the live demo and in the slow demo test | PASS |
| 5 | Event grouping across mixed offsets (UTC note + IST photo) | `test_text_note_groups_with_capture_across_offsets` — failed before the fix, passes now | PASS (after fix) |
| 6 | Voice pipeline on real audio | `test_voice_pipeline_end_to_end`: 2 speakers, 16 utterances, "ami" labelled | PASS |
| 7 | Canonical person linking (voice) | live demo: candidates `ami`/`nik`, caregiver confirm → `confirmed` | PASS |
| 8 | Face pipeline on a real photo | `test_face_identify_real_model`: 1 face detected | PASS (identity = unknown, gallery empty) |
| 9 | Assistant "who visited" | live demo: "You had a visitor: ami (self), nik (friend of ami)." | PASS |
| 10 | Assistant memory answer with citations | "We talked about the garden and about the new fence." + 2 citations | PASS |
| 11 | Abstention without evidence | Nobel-prize question → abstained with no citations | PASS |
| 12 | Reminder from family message | "…blood pressure tablet tomorrow at 9 in the morning" → due `2026-12-14T09:00:00+05:30`, medical=1, status pending | PASS |
| 13 | Medical guardrail for speech-only reminders | `test_medical_auto_reminder_needs_confirmation` → `needs_scheduling` | PASS |
| 14 | Duplicate commitment suppression | `test_duplicate_commitment_suppressed` | PASS |
| 15 | Delivery, ack, snooze, missed | `test_delivery_and_acknowledgement`, `test_missed_reminder`; live demo ack/snooze | PASS |
| 16 | Roles and permissions | `test_role_enforcement`; patient token gets 403 on `/api/audit` | PASS |
| 17 | Expiring share link without login | live demo: redeem 200, media 200 (1,388,240 bytes), dashboard 401 | PASS |
| 18 | Evidence playback in the browser | in-app browser: photo rendered, audio control shows 0:28 | PASS (after cookie fix) |
| 19 | Restart persistence | slow demo test re-opens the DB: event, utterances and acked task survive | PASS |
| 20 | Live job queue UI | Device & Models listed 3 completed jobs with priorities | PASS |
| 21 | Patient mode | in-app browser: calm screen, answer spoken via speechSynthesis | PASS (visual); audio output UNVERIFIED |
| 22 | Live voice question `/api/ask/voice` | Windows SAPI-synthesized "What did we talk about?" → heard correctly, answered from memory in **16.0 s** (model load included); a 29 s conversation clip is rejected with "Please ask me one short question" | PASS |
| 23 | Phone client / WebRTC capture | not built | **NOT IMPLEMENTED** |
| 24 | Native pywebview window | `python -m comem desktop` not launched | **NOT RUN** |
| 25 | Malayalam speech | no Malayalam audio tested | **NOT RUN** |
| 26 | Photo understanding (VLM) | not built | **NOT IMPLEMENTED** |

## Real-model demo transcript (excerpt)

From `reports/demo_e2e_output.txt` (live server, real models):

```
title: Conversation with ami, nik
  [  0.00-  0.48] ami: Nick?
  [  1.14-  2.16] ami: Is that you at the door?
  [  5.30-  5.90] nik (friend of ami): It's me.
  ...
  [ 17.98- 20.48] ami: We talked about the garden and about the new fence.
Q: Who visited me today?   A: You had a visitor: ami (self), nik (friend of ami).
Q: What did we talk about? A: We talked about the garden and about the new fence.
Q: Who won the Nobel prize in 2019? A: I don't know. I couldn't find anything about that in your memories.
task … 'Take my blood pressure tablet tomorrow at 9 in the morning' due=2026-12-14T09:00:00+05:30 status=pending
```

## Defects found during testing and fixed

| Defect | Effect | Fix |
| --- | --- | --- |
| `WorkerPool._summarize_event` missing | every voice job failed after storing utterances | implemented deterministic extractive summary + FTS refresh |
| Person stayed `candidate` after link confirmation | "who visited" always abstained | confirming a named person's link promotes them to `confirmed` |
| Dashboard counted only `role='family'` messages | family messages showed 0 | count all messages on the local day |
| Dashboard "today" compared a UTC date to local ISO strings | events could vanish from Today | parse instants and compare in the configured timezone |
| `/api/jobs` returned an envelope, demo expected a list | demo crashed | fixed the client |
| `remember` button sent `{text}` to a route expecting `{question}` | 422 on every use | fixed payload + user feedback |
| Media `<audio>`/`<img>` could not authenticate | evidence never played | login now sets an HttpOnly `comem_token` cookie |
| Event grouping used string `BETWEEN` | UTC notes never joined IST captures | compare parsed instants |
| Patient answer area pre-filled "I am listening." | confusing before any question | empty until an answer exists |
| Medical label always said "requires caregiver confirmation" | misleading on acknowledged tasks | only shown while `needs_scheduling` |
| Rename response lacked `display_label` | API test failure | registry returns it |
| `health()` crashed on non-dict `device_key` | HTTP 500 on health | filter dict entries |

## Known test limitations

- The voice/face modules are exercised with the evaluation databases configured in
  `config.yaml`; production voiceprints must be enrolled before the demo names are meaningful.
- The face gallery is empty, so face recognition is verified only up to "unknown".
- The slow tests share one CPU; timings vary between runs (see benchmark report).

---

## Source-repository acceptance run - 13 December 2026

Layout tested: `Cognimemory\` (backend, frontend, ai, phone, scripts, models, database), data in
`%LOCALAPPDATA%\Cognimemory\data`, venv at `Cognimemory\.venv`.

| # | Check | Result | Evidence |
|---|---|---|---|
| 1 | Install with `install.bat` | PASS | 21 steps, idempotent, asked before model download, created folders, DB, `config.yaml`, shortcut |
| 2 | Dependencies / venv | PASS | Python 3.12.10 venv at repo root, combined `requirements.txt`, clean `npm install` |
| 3 | Database + migrations | PASS | `comem.db` in `%LOCALAPPDATA%\Cognimemory\data`, demo data seeded |
| 4 | Model config valid | PASS | `scripts\validate_config.py` valid, Ollama reachable |
| 5 | Desktop shortcut | PASS | `C:\Users\LENOVO\Desktop\Cognimemory.lnk` created by `make_shortcut.ps1` |
| 6 | Shortcut launch | PASS | backend on 8770 and Next.js on 3000 started; Edge app window "Cognimemory" opened |
| 7 | Backend health | PASS | `GET /api/health` 200 |
| 8 | Frontend served | PASS | `GET http://localhost:3000/login` 200 |
| 9 | Browser opens app | PASS | Edge app-mode window at `http://localhost:3000` |
| 10 | Real LLM interaction | PASS | `POST /api/chat` "What did Anu bring when she visited?" -> "Anu brought a bag of mangoes when she visited." model `lfm3-omni:latest`, 22.4 s, `llm_error: null` |
| 11 | Memory retrieval + citations | PASS | citations `ev_visit_anu`, `ev_function_plan` with readable dates |
| 12 | Abstention | PASS (earlier run) | "I don't have that information in my records..." |
| 13 | Voice | PASS (earlier run) | Kokoro TTS spoke the answer, Stop speaking interrupts, faster-whisper STT |
| 14 | Phone pairing | PASS (earlier run) | QR page served from `phone/pair.html`, photo upload through the Cloudflare tunnel |
| 15 | Stop + relaunch, data intact | PASS | `stop.bat` then `launch.bat`; demo memories, messages, reminders still present |
| 16 | Unit/integration tests | PASS | `pytest -q` from `backend`: 49 passed, 4 skipped |

### Sidebar layout fix - 13 December 2026

Reported problem: the left navigation panel scrolled away with the page content.

Change: in `frontend/components/shell.tsx` the `<aside>` changed from `lg:static` to
`lg:sticky lg:top-0 lg:h-screen lg:shrink-0`, with `lg:items-start` on the flex wrapper. Below
1024 px it stays an off-canvas drawer.

Verification: real headless Edge over CDP, viewport 1440x600, logged in as `lakshmi`,
`scripts/verify_sidebar.mjs`:

| Page | Page scrollable | Scroll applied | Sidebar position | Sidebar top before/after | Result |
|---|---|---|---|---|---|
| `/timeline` | yes (2400 px) | 600 px | sticky | 0 / 0 | PASS |
| `/overview` | yes | 284 -> 477 px | sticky | 0 / 0 | PASS |

Compiled CSS contains `.lg\:sticky{position:sticky}.lg\:top-0{top:0}`; the aside keeps full
viewport height at both scroll positions, so it no longer moves with the page. Also fixed in
this run: `/overview` shows readable dates (`formatWhen` in `lib/api.ts`) instead of raw ISO
strings.

### Not tested in this run

- Clean copy of the repository on a second machine (install verified on this machine only).
- Phone pairing after the restart (verified in the previous run, not re-run).

### Hidden launch - 13 December 2026

launch.bat now re-launches itself through scripts\run_hidden.vbs (WScript.Shell.Run window=0) and starts the backend and web server through the same hidden runner; the desktop shortcut targets wscript.exe directly, so no console flashes.

| Check | Result |
|---|---|
| Shortcut -> services start with no visible console | PASS (0 cmd/powershell/conhost/python/node windows with a window handle) |
| Shortcut -> only the app window appears | PASS (single Edge window titled 'Cognimemory') |
| Backend / frontend reachable after hidden start | PASS (200 / 200) |
| Second shortcut press while running | PASS (reuses services, opens app window, no new windows) |
| Log | PASS (logs\launch.log: 'launch requested', 'starting the backend', 'starting the web application', 'app window opened') |
