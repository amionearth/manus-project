# Cognimemory Web App (backup client)

Next.js 15 (App Router, TypeScript, Tailwind, TanStack Query, lucide-react) front end for the
COMEM FastAPI backend. The backend does all memory, model and storage work; this app only renders
real API data and proxies `/api/*` to `http://127.0.0.1:8770`.

## Run locally

```powershell
cd C:\Users\LENOVO\Desktop\project\manus\COMEM
powershell -ExecutionPolicy Bypass -File start_local.ps1
```

Or separately:

```powershell
# backend
C:\Users\LENOVO\Desktop\project\manus\voice-system\.venv\Scripts\python.exe -m comem serve --port 8770
# web (build once, then start)
cd webapp; npm install; npm run build; npm run start
```

Open http://localhost:3000 and log in with the local admin account stored in
`COMEM\data\admin_credentials.txt` (never commit or share that file).

## Features

- Login/session via the backend cookie; roles enforced by the API.
- Caregiver pages: Overview, Ask Memory (text + voice), Memory Timeline with evidence detail,
  People, Photos (camera capture + file upload), Audio, Tasks & Reminders, Family Messages,
  Daily Memory Book, Insights, Device & Models, Privacy & Settings.
- Patient mode at `/patient`: large text, voice question button (browser speech recognition),
  reminders and "remember this" note capture.
- Live updates: SSE endpoint `/api/stream` feeds `components/live.tsx`, which invalidates
  TanStack Query caches when event/task counts change.
- PWA: manifest, service worker (never caches `/api`), offline page.

## Known limitations

- Speech recognition uses the browser Web Speech API (Chrome/Edge); no server STT in this path.
- HTTPS is not enabled locally yet; camera works on `localhost` (secure context) but LAN access
  needs HTTPS for camera/microphone.
- Remote family access via Cloudflare Tunnel is documented but not configured (HUMAN-REQUIRED).
