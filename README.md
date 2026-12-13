# Cognimemory

Cognimemory is a memory companion for someone living with dementia, their family and their
caregivers. It records visits, conversations, photos and reminders on your own computer and
turns them into something you can ask about in plain language: *"Who came yesterday?"*,
*"What did Anu bring?"*, *"What did the doctor say about my tablet?"*

Everything runs on `127.0.0.1`. No photo, voice recording, transcript or name is sent to a
cloud service. It is a **web application** that runs locally: a Python backend, a Next.js
frontend and your browser. There is no Electron, no Tauri and nothing to compile.

---

## 1. What it does

| Feature | What you get |
|---|---|
| Memory timeline | Every visit, photo and conversation, with the original file and a SHA-256 fingerprint |
| Conversation | Ask by typing or speaking; answers are grounded in stored memories, cite them, and say "I don't have that" instead of inventing |
| People | One identity per person across voice and face; caregivers confirm names |
| Reminders | "Remind me to take my tablet tomorrow at 9" becomes a real reminder |
| Family messages | A shared thread between the patient, family and caregiver |
| Patient mode | Large buttons, spoken answers, today's reminders and appointments |
| Phone capture | Scan a QR code; the phone becomes a camera and microphone in the room |
| Demo household | A clearly labelled fictional family so you can try everything safely |

## 2. Architecture

```
Cognimemory/
├── frontend/                 Next.js 15 web application (React, Tailwind)
├── backend/                  FastAPI application (Python package "comem")
│   ├── comem/                API, chat, capture, family, reminders, pairing…
│   └── tests/                pytest suite
├── ai/
│   ├── voice-system/         diarization (pyannote), speaker ID, STT (faster-whisper)
│   ├── face_identifier/      face detection and recognition (YuNet + SFace)
│   └── memory_core/          structured memory, hybrid retrieval, consolidation
├── phone/                    Phone capture page served at /pair
├── database/migrations/      Schema notes (migrations run automatically at start)
├── models/manifest.json      Which AI models are needed and how to get them
├── scripts/                  install / launch / update / diagnose / uninstall
├── data/                     Empty in the repository; real data lives in %LOCALAPPDATA%
├── logs/                     backend.log, frontend.log, install.log, diagnostics
├── config.yaml               Your configuration (created from config.example.yaml)
├── requirements.txt          Python dependencies
└── .env.example              Optional environment overrides
```

Data flow: browser → Next.js (`:3000`) → FastAPI (`:8770`) → SQLite + media files. Voice and
photo processing runs in background workers using the models in `ai/`. The conversational
answers come from a local Ollama model; if it is not installed the built-in rule engine answers.

**Your memories never live in the repository.** The database, photos, recordings, transcripts
and backups are stored in `%LOCALAPPDATA%\Cognimemory\data` (change it with `COMEM_DATA_DIR`).
Copying a new version of the source code over this folder, or running `update.bat`, cannot
delete them.

## 3. Prerequisites

| Item | Needed for | Where to get it |
|---|---|---|
| Windows 10 or 11 (64-bit) | everything | — |
| Python 3.10–3.12 (3.12 recommended) | backend and AI | python.org — tick "Add python.exe to PATH" |
| Node.js 18+ (LTS) | the web interface | nodejs.org |
| Ollama | natural conversational answers | ollama.com |
| 10 GB free disk | packages and models | — |
| A microphone and/or camera | recording visits | built into most laptops |

`install.bat` checks all of this and tells you exactly what is missing. Speech and face models
are already in the `ai/` folder; only the language model is a separate download.

## 4. First-time installation

1. Copy the `Cognimemory` folder anywhere you like (for example `C:\Cognimemory`). Do not put it
   in OneDrive or a folder that syncs to the cloud.
2. Double-click **`scripts\install.bat`**.
3. It checks Windows, Python and Node.js, creates `.venv`, installs the Python packages
   (including the CPU builds of PyTorch), installs and builds the web application, creates the
   database, validates the configuration, detects your hardware, reports which AI models are
   present, and — only after asking you — downloads the language model.
4. It briefly starts the backend to confirm it answers, builds the web app, and creates a
   **Cognimemory** shortcut on your desktop.
5. Sign in with the administrator account. The password is in
   `%LOCALAPPDATA%\Cognimemory\data\admin_credentials.txt`; read it once and change it in
   **Privacy & Settings**.

Running `install.bat` again is safe: it reuses the existing environment and packages, never
touches your data, and only rebuilds what is missing. To install without being asked anything,
run `install.bat /quiet` — optional model downloads are skipped and can be added later.

**Try it first with the demo household.** The sign-in page has buttons for Lakshmi (patient),
Anu (daughter), Rahul (son) and Meera (caregiver); the password `Demo1234!` is filled in for you.
These are fictional people, and an administrator can rebuild the demo at any time from
**Privacy & Settings → Reset demo data**.

## 5. One-click launching

Double-click the **Cognimemory** desktop shortcut (or `scripts\launch.bat`). It starts the
backend, waits until it answers, starts the web application, waits until it answers, and then
opens `http://localhost:3000` in an app-style Edge/Chrome window. If either service is already
running it is reused instead of started twice. If something fails, it says which log file to
read. To stop everything, run `scripts\stop.bat` (or sign out and close the app window).

The first launch after `install.bat` may take up to a minute while the AI modules load.

## 6. Phone pairing

1. On the computer: **Device & Models → Add device**. A QR code appears.
2. On the phone (same Wi-Fi): scan the QR code. The browser opens the pairing page.
3. The computer shows the request; press **Approve**. The phone is now a trusted capture device.
4. On the phone you can take a photo or record a voice note; it lands in the timeline within
   seconds and is processed by the AI like any other capture.

For a phone on another network, start a tunnel and use its address:
`cloudflared tunnel --url http://localhost:8770` prints a public HTTPS address; open
`<address>/pair` on the phone and scan/enter the pairing code. HTTPS is required for the phone
camera and microphone.

## 7. Local network access

Family members on the same Wi-Fi can open `http://<computer-ip>:3000` if you allow port 3000
through Windows Firewall (the app itself listens on `127.0.0.1`, so this is an explicit choice).
They create their own account on the sign-in page or receive one from the administrator, and
can then read the timeline, ask questions and post messages according to their role
(admin, family, readonly, patient).

## 8. AI model installation

| Model | Size | How |
|---|---|---|
| faster-whisper `small` (speech to text) | ~500 MB | downloaded on first use |
| pyannote `speaker-diarization-community-1` | ~100 MB | needs a free Hugging Face token (`HF_TOKEN`) and one click on "Agree" on the model page |
| YuNet + SFace (faces) | ~40 MB | already in `ai/face_identifier/models` |
| memory core (retrieval) | local code | already in `ai/memory_core` |
| `lfm3-omni` (conversation) | ~2 GB | `ollama pull lfm3-omni` |

Check what is installed at any time:

```bat
.venv\Scripts\python.exe scripts\check_models.py --status
```

## 9. Using the patient interface

Open `http://localhost:3000/patient` (or press **Open patient mode** in the menu). The screen
greets the person by name, shows the date in words and offers four large buttons: **Ask
Cognimemory**, **Voice conversation**, **My memories** and **Family messages**. Below them are
today's reminders with readable times, upcoming appointments, recent memories and the latest
messages. A note box at the bottom saves anything the person wants to remember.

Answers are shown as large text and read aloud; **Repeat** speaks again and **Stop speaking**
interrupts. When something was never recorded the answer says so instead of guessing.

## 10. Using the caregiver interface

Sign in as an administrator or family member:

| Page | Purpose |
|---|---|
| Overview | Today at a glance |
| Ask Memory | The same conversation, with citations and a model badge |
| Memory Timeline | Every event; open one for the photo, transcript, speakers and SHA-256 |
| People | Rename candidates, merge duplicates, see voice/face links |
| Photos / Audio | Original files, never modified by the AI |
| Tasks & Reminders | Create, acknowledge, snooze |
| Family Messages | Shared thread; "remind me…" becomes a task |
| Daily Memory Book | Day summary you can print |
| Device & Models | Module status, job queue, hardware, phone pairing |
| Privacy & Settings | Account, privacy, reset demo data |

## 11. Memory search and voice conversation

Questions go through retrieval first (people, events, transcripts, tasks and the memory core),
then the language model composes the answer using only those memories and the last few turns of
the conversation. Every answer lists the memories it used; press one to see the original photo
or transcript. Pressing **Speak** records a question, transcribes it with faster-whisper and
answers in the same way; answers are spoken with the browser's speech synthesis.

## 12. Automatic photo and audio capture

Any paired phone, the web interface, or a script can post a file to `/api/capture` with a
timestamp that includes a time zone. Captures within ten minutes of each other are grouped into
one event (the conversation and the photo of the same visit). A background worker then runs
diarization, speech-to-text, speaker matching and face recognition, and stores one row per
utterance with its speaker, start time and confidence.

## 13. Troubleshooting

| Symptom | Fix |
|---|---|
| `install.bat` says Python or Node is missing | Install it from the links in section 3, tick "add to PATH", open a new window and run again |
| The app window does not open | Run `scripts\launch.bat` and read the message; check `logs\backend.log` and `logs\frontend.log` |
| "Language model offline" on Ask Memory | Start Ollama; run `ollama pull lfm3-omni` once |
| The phone page will not use camera/microphone | It must be opened over HTTPS (use the tunnel address) |
| "This connection is not private" on the phone | Accept the self-signed certificate ("Advanced → proceed") |
| Pairing code rejected | The code expired; create a new device on the computer |
| Answers are slow | CPU-only inference takes 10–40 s per answer on a laptop |
| Anything else | Run `scripts\diagnose.bat`; it writes a report to `logs\` |

## 14. Updating

Run **`scripts\update.bat`**. It stops the services, backs up the database, pulls the latest
source (if this is a git checkout), updates the Python packages, rebuilds the web application,
re-applies migrations and reports what changed. If you copied the folder instead of cloning it,
copy the new files over the old ones and then run `update.bat`.

## 15. Backing up and restoring data

Back up: stop the app and copy `%LOCALAPPDATA%\Cognimemory\data` to an external drive
(the database, media, backups and certificates are all inside it). A consistent database copy
without stopping is also possible with `python -m comem backup` from the `backend` folder.

Restore: close the app, replace that folder with your copy, and start the app again.

## 16. Tests

```bat
cd backend
..\.venv\Scripts\python.exe -m pytest -q              :: 49 fast tests
set RUN_SLOW=1 && ..\.venv\Scripts\python.exe -m pytest -q   :: + real models (slow)
```

See `TEST_REPORT.md` for measured results, including the failures that were found and fixed.

## 17. Project documents

`USER_GUIDE.md` (non-technical walkthrough), `PAIRING.md`, `docs/PRIVACY_AND_SECURITY.md`,
`docs/DATA_SCHEMA.md`, `KNOWN_LIMITATIONS.md`, `CHANGELOG.md`, `TEST_REPORT.md`.
