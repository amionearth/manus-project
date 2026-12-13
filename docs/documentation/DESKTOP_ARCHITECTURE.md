# Cognimemory desktop architecture

Cognimemory 1.0 is a native Windows application built with Python 3.12 and
PySide6/Qt 6 Widgets. The web UI from the earlier COMEM build remains available
only for the family portal; it is not the desktop product.

## Processes

| Process | Role |
|---|---|
| `Cognimemory.exe` | GUI + embedded engine. One instance per user session. |
| `Cognimemory.Worker.exe` | Same binary, headless mode (`--worker` or filename ends with `Worker`). Runs the engine without a window for diagnostics or a family-portal backend. |

The GUI starts the engine (`ComemService`) in-process. This is deliberate: one
owner of the SQLite database and one scheduler per user, no loopback HTTP
server for local use, no IPC failure modes. The prompt allows "typed internal
services"; the controller and `desktop_app/services/*` are exactly that layer.
Heavy work never runs on the GUI thread:

- capture processing runs in the engine's worker threads;
- questions (`ask`) run on a `QThreadPool` task;
- reminders run on the engine's scheduler thread and reach the tray through a
  Qt signal (queued to the GUI thread).

The engine's `LiveGate` (P0) still pauses background inference while a question
is being answered. "Pause Background AI" sets a separate flag
(`jobs.BACKGROUND_PAUSED`) that stops new background jobs but never stops the
reminder scheduler.

## Source layout

```
desktop_app/
  main.py               entry point (GUI or --worker)
  app.py                QApplication, tray, notifications, windows, quit
  main_window.py        sidebar navigation + 11 pages
  patient_window.py     simplified large-button mode
  onboarding.py         first-run wizard (system, models, health)
  app_controller.py     owns ComemService; typed services; Qt signals
  app_lifecycle.py      startup-at-login (HKCU Run), executable command
  single_instance.py    QLocalServer lock + activation
  paths.py              %LOCALAPPDATA%/Documents layout, config generation
  services/             memory, people, photo/audio, reminder, family, device
  ui/pages/             overview, ask, timeline, people, photos, audio,
                        reminders, family, daily, device, settings
  ui/dialogs/           camera, event detail, photo viewer, person/identify,
                        remember, caregiver auth
  ui/widgets.py         cards, event rows, audio player, photo tiles
  ui/theme.py           calm light QSS theme
  resources/            icon (.ico/.png)
```

## Data

Config, database, logs, cache and temp live under
`%LOCALAPPDATA%\Cognimemory`; media, exports and backups under
`Documents\Cognimemory`. The first run writes `config.yaml` with absolute paths
to the bundled AI modules (`resources\modules\...`) or the development folders.
Uninstalling keeps all user data.

## AI modules

`memory_core`, `voice_labeler` and `face_identifier` are copied unchanged into
`resources\modules` at build time. They are loaded by path at runtime, so their
own configuration, thresholds and databases remain the single source of truth.
Phone capture is still not integrated (see KNOWN_LIMITATIONS.md).

## Packaging

`scripts\build_windows.ps1` stages the modules and runs PyInstaller (onedir,
windowed). `scripts\package_windows.ps1` compiles `installer\setup.iss` with
Inno Setup 6 into `dist\Cognimemory-Setup.exe`. Models are not bundled; voice
models are gated on Hugging Face.
