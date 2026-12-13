# Cognimemory Desktop — installation and troubleshooting

Cognimemory is a native Windows application (Python + PySide6/Qt 6 Widgets). It
does not open a browser, does not run a localhost dashboard for normal use, and
does not need Python on the target computer.

## 1. Install

1. Run `Cognimemory-Setup.exe`.
2. Accept the default folder (`C:\Program Files\Cognimemory`) or choose another.
3. Optionally tick *Create a desktop shortcut* and *Start Cognimemory when
   Windows starts*. Both can be changed later.
4. Finish; the app starts automatically unless the installer was run silently.

The installer registers an uninstaller in *Settings → Apps* and creates a Start
Menu entry. Your memories are **not** stored in the installation folder:

| Kind | Location |
|------|----------|
| Configuration | `%LOCALAPPDATA%\Cognimemory\config` |
| Database | `%LOCALAPPDATA%\Cognimemory\databases\cognimemory.db` |
| Logs | `%LOCALAPPDATA%\Cognimemory\logs\cognimemory.log` |
| Media | `Documents\Cognimemory\media` |
| Backups | `Documents\Cognimemory\backups` |

Uninstalling removes the program only. The folders above are kept by design;
delete them manually only if you want to erase the data.

## 2. First launch

The setup wizard shows your hardware, checks the camera/microphone, lists the
AI modules and runs a health check. The first-run caregiver password is written
to `%LOCALAPPDATA%\Cognimemory\databases\admin_credentials.txt`; keep it private
and change it in the family portal.

## 3. Daily use

- **Tray icon**: right-click for Open Application, Ask Memory, Remember This,
  Open Camera, Pause/Resume Background AI, Phone Status, System Status,
  Settings, Exit. Closing the window hides it to the tray; *Exit Cognimemory*
  really stops the engine.
- **Patient Mode** (top-right button): four very large buttons. Returning to
  caregiver mode asks for a caregiver password.
- **Notifications**: reminders and family messages raise Windows toasts. Click
  a toast to open the relevant page. Notification text hides details by default
  (Settings → *Hide reminder and message details in notifications*).
- **Reminders** keep running while the window is hidden because the scheduler
  lives in the background engine threads, not in the window.

## 4. Where models come from

Large models are not shipped in the installer.

- Voice models (`pyannote/speaker-diarization-community-1`,
  `pyannote/wespeaker-voxceleb-resnet34-LM`) are **gated**: you need a Hugging
  Face account, accepted model terms and `HF_TOKEN` set before first voice use.
- The Whisper model is downloaded by `faster-whisper` on first use.
- Face models (YuNet/SFace, ~37 MB) are bundled with the module code.

If a module is missing, Device & Models shows it as not available and the app
keeps working for the other features (honest degradation).

## 5. Troubleshooting

| Symptom | What to do |
|---|---|
| Double-clicking does nothing | An instance is already running: look in the tray. If not there, start it once from the Start Menu and check the log. |
| "Another instance" behaviour | Only one scheduler is allowed; the second launch focuses the first window. |
| No window after login start | The app starts minimised in the tray when started with `--minimized`. |
| No toast notifications | Windows Focus Assist / Do Not Disturb, or notifications disabled for Cognimemory in Settings → System → Notifications. |
| Microphone button greyed out | No input device detected (Settings → System → Sound). |
| Camera shows an error | Another app may hold the camera; close it and reopen the dialog. |
| Voice module unavailable | `HF_TOKEN` missing or models not downloaded; see section 4. |
| Engine error on start | Check `%LOCALAPPDATA%\Cognimemory\logs\cognimemory.log`. A damaged database can be restored from a backup in Settings → Back up now. |
| High memory use | The AI modules load torch on first voice/face work; Pause Background AI stops new inference but does not unload models. |
| Reminder not shown | Reminders that are more than 12 hours late are marked *missed* (guardrail) and not toasted. |

## 6. Building from source (developers)

```powershell
# from COMEM\
python desktop_app\main.py            # run the app
python desktop_app\main.py --worker   # headless engine only
.\scripts\build_windows.ps1           # PyInstaller onedir build -> dist\Cognimemory
.\scripts\package_windows.ps1         # Inno Setup -> dist\Cognimemory-Setup.exe
.\scripts\clean_build.ps1             # remove build and dist
```

Why PyInstaller rather than Nuitka: the AI modules are kept outside the frozen
binary (they are loaded from `resources\modules` at runtime) and import torch,
pyannote and faster-whisper lazily inside functions. Nuitka's static import
analysis does not see those imports; PyInstaller's `hiddenimports`/hooks do.
The runtime result is the same single-file-folder app.

## 7. Verified vs not verified

See `DESKTOP_TEST_REPORT.md` for the exact list of tests that were run on this
machine and the items that remain NOT RUN (for example a clean Windows 11
machine without Python, and a real reboot test).
