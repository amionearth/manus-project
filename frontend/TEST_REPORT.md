# Cognimemory Web App — Test Report

Date: 2026-12-13. All tests run against the real FastAPI backend (`127.0.0.1:8770`,
real database `COMEM/data/comem.db`) through the Next.js production server on
`http://localhost:3000`. No mocked responses.

| # | Test | Result | Evidence |
|---|------|--------|----------|
| 1 | `npm run build` (production build) | PASS | Compiled successfully; 16 routes |
| 2 | Login through web proxy (`POST /api/auth/login`) | PASS | HTTP 200, cookie session |
| 3 | Caregiver pages render (overview, ask, timeline, people, photos, audio, tasks, family, daily, insights, device, settings) | PASS | All HTTP 200, SSR HTML 20–24 KB |
| 4 | Ask Memory with real model answer | PASS | "You had a visitor: ami (self), nik (friend of ami)." with citations |
| 5 | Answer normalization (spoken_answer → display) | PASS | askQuestion/askVoice map spoken_answer, caregiver_answer, citations, repeat_count |
| 6 | Live updates SSE (`GET /api/stream`) | PASS | Stream 200, first frame `{"events":3,"latest":"2026-12-13T01:30:53+05:30","open_tasks":1}` |
| 7 | Photo capture upload through proxy (`POST /api/capture`) | PASS | Created `src_18f0b1bd205a3a00988c30a6`, event `evt_18f0b1bd21393020e9a9e260` |
| 8 | PWA assets (`manifest.webmanifest`, `offline.html`) | PASS | HTTP 200 |
| 15 | Self-service signup (`POST /api/auth/register`) | PASS | Created testuser7860 (role family), session cookie set, `/api/auth/me` returns it, timeline visible (3 events) |
| 9 | Camera live preview (getUserMedia) | NOT RUN (human) | Needs interactive browser + camera permission |
| 10 | Voice question (Web Speech API) | NOT RUN (human) | Needs Chrome/Edge microphone |
| 11 | Responsive/visual check (mobile + desktop) | NOT RUN | Playwright not installed; manual check required |
| 12 | HTTPS local + Cloudflare Tunnel remote access | NOT RUN | Not configured yet |
| 13 | PWA install prompt on phone | NOT RUN (human) | Needs HTTPS or localhost on device |
| 14 | Role-based access (trusted family / read-only) | NOT RUN | Needs creating family accounts |

## Known limitations

- Browser speech recognition only (no server STT wired to this path yet).
- Local HTTP only; camera/mic on other LAN devices require HTTPS.
- SSE invalidates caches every change; it does not push per-user events.
