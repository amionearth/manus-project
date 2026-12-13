# Cognimemory — How to Use

Cognimemory is a memory companion for someone living with dementia, their caregivers and their
family. Everything stays on your own computer: photos, voice notes, people, reminders and the AI
models that understand them. Nothing is uploaded to a cloud service.

This guide is written for three kinds of people:

1. **The caregiver (administrator)** — installs the app, sets it up and looks after it.
2. **The patient** — the person using Cognimemory day to day.
3. **Family members** — relatives who want to see memories, ask questions and stay in touch.

You can read only the section that applies to you, but the caregiver should read Part 1 first.

---

## Part 1 — Installing and setting up (caregiver / administrator)

### 1.1 What you need

| Item | Minimum | Recommended |
|---|---|---|
| Windows | Windows 10 (64-bit) | Windows 11 (64-bit) |
| Processor | 4 cores | 6+ cores |
| Memory | 8 GB RAM | 16 GB RAM |
| Free disk space | 25 GB | 60 GB (leaves room for the AI models) |
| Internet | Only for the one-time download | — |

Cognimemory runs as a local web app: a small server on your own computer serves the pages, and
you use them in a dedicated app window. Nothing is sent to the internet. The speech and face
models are installed once by `install.bat`; the conversational model is a one-time Ollama
download (see 1.4). After that, Cognimemory works fully offline.

Cognimemory is delivered as an ordinary source folder, not a compiled program. That keeps it
inspectable and easy to update, but it means the folder must stay on this computer: do not move
the `Cognimemory` folder after installing, or the shortcut will stop working.

### 1.2 Installing and starting

You need two free tools first (one time): **Python 3.12** from https://www.python.org/downloads/
(tick "Add python.exe to PATH") and **Node.js 20 or newer** from https://nodejs.org.

1. Unzip or copy the `Cognimemory` folder somewhere permanent, for example
   `C:\Users\<you>\Cognimemory`.
2. Double-click **`install.bat`** inside that folder. It checks Windows, Python and Node,
   creates a private Python environment, installs the dependencies, creates the folders and the
   database, writes your `config.yaml`, and checks the hardware. It asks before downloading any
   large AI model, so you can skip those and add them later by running `install.bat` again.
3. When it finishes it offers to create a **Cognimemory** shortcut on the Desktop.
4. Double-click that shortcut. The servers start completely in the background (no terminal or console window ever appears), and the app opens in its own
   window (Edge or Chrome in "app mode", so there are no tabs or address bar). Only that window is visible; to start it by hand later, run `scripts\launch.bat`, which also stays hidden.
5. Closing the app window stops Cognimemory. Launching the shortcut again is safe: if it is
   already running, the existing window is reused instead of starting a second copy.

Your code lives in the `Cognimemory` folder. Your memories live separately in
`%LOCALAPPDATA%\Cognimemory\data`; reinstalling, updating or uninstalling never deletes them.
Logs are written to the `logs` folder inside `Cognimemory`.

If the app window does not open by itself, type **http://localhost:3000** into your browser.

### 1.3 First launch

1. The first start creates the local database and your administrator account.
2. Sign in with the administrator username. The first password is stored in the file
   `%LOCALAPPDATA%\Cognimemory\data\admin_credentials.txt` — open it once, write the password
   down somewhere safe, and change it from **Settings**.

**Try it before adding real memories.** The database already contains a completely fictional
demo household. On the sign-in page, press one of the four demo buttons; the password is filled
in for you (`Demo1234!`).

| Button | Signs in as | You see |
|---|---|---|
| Lakshmi (patient) | the person being cared for | the patient home screen with reminders and messages |
| Anu (daughter) / Rahul (son) | family members | the full caregiver and family view |
| Meera (caregiver) | the caregiver | the full caregiver and family view |

While you are signed in as one of them, a yellow **Demo household** banner appears at the top of
every page. To wipe scribbles you made while trying things out, sign in as the administrator,
open **Privacy & Settings** and press **Reset demo data**: the demo people, memories, photos,
reminders and messages are rebuilt exactly as they were. Your own memories are never touched.

### 1.4 AI Setup wizard (one time)

Speech recognition, speaker identification and face recognition models travel inside the
`ai` folder and are set up by `install.bat`. The conversational answers need one extra piece: the local
language model server, **Ollama**.

1. Install Ollama from https://ollama.com/download (one time, needs internet).
2. Open a terminal once and run `ollama pull lfm3-omni` (about 2 GB). Ollama keeps running in
   the background from then on.
3. Open **Ask Memory**. The badge at the top shows **Local model: lfm3-omni:latest** when it is
   ready. If it says **Language model offline**, start Ollama (Start Menu → Ollama) and reload
   the page.

Until Ollama is installed, Ask Memory still works: it answers from the stored memories with the
simpler built-in rule engine instead of the conversational model.

### 1.5 Self-test

Open **Device & Models**. It shows which AI modules are loaded, the background job queue and
CPU, memory and disk use. If a module shows as unavailable, check the log folder mentioned in
1.2 and restart the app.

### 1.6 Letting the app run in the background

Cognimemory runs only while its window is open. Leave the window open (you can minimise it) on
the computer used by the patient so reminders and family messages arrive. Closing the window
stops the servers cleanly; nothing is lost.

To have it ready every morning, right-click `Cognimemory.exe` in
the `scripts` folder and choose **Create shortcut**, then press `Win+R`, type `shell:startup`
and move the shortcut into that folder. (The desktop shortcut works the same way.)

### 1.7 Adding the people in the patient's life

1. Open **People**.
2. Click **Add person**, type their name and relationship (son, daughter, friend, nurse).
3. Add a photo by dragging it in or using the camera. The face model learns to recognise them, so
   later photos and conversations can be linked to the right person.
4. For each person, choose whether they may see the timeline (family) or only photos (read-only).

Good photographs help a lot: one clear, front-facing photo per person is enough to start.

### 1.8 Turning on reminders

1. Open **Tasks & Reminders**.
2. Click **New reminder**, choose the action ("take the blue pill"), the time, and whether it
   repeats daily.
3. Reminders pop up as Windows notifications and are also spoken aloud if speech is enabled.
4. When the patient acknowledges one, it is marked done. If they ignore it, it repeats after the
   interval you set in Settings.

### 1.9 Privacy settings

Open **Privacy & Settings**:

- **Auto-delete** — choose how long raw audio and photos are kept before being reduced to text.
- **Family sharing** — choose which events family members may see.
- **Pause all capture** — one switch stops cameras, microphones and the background worker.
- **Export** — save a copy of memories as readable text or a backup archive.
- **Delete a memory** — permanently removes the event, its media and its links to people.

All of this happens on your computer. No data leaves the machine.

---

## Part 2 — Using Cognimemory as the patient

The patient screen is deliberately simple: large buttons, large text and very few choices.

### 2.1 Opening patient mode

Ask your caregiver to sign in with your patient account, or press **Open patient mode** in the
menu. The screen greets you by name ("Hello, Lakshmi"), shows today's date in words ("Sunday,
December 13"), and offers four large buttons:

- **Ask Cognimemory** — a conversation.
- **Voice conversation** — the same conversation, starting with the microphone.
- **My memories** — photos and conversations.
- **Family messages** — what your family has written to you.

Below the buttons the same page lists today's reminders with the day and time written out ("Sun,
Dec 13, 03:00 PM"), upcoming appointments, recent memories and the latest family messages.

### 2.2 Asking about a memory

1. Press **Ask Cognimemory**.
2. Either type, or press the **Speak** button and talk: *"What did Anu bring when she visited?"*
3. Press **Stop** when you have finished speaking. The answer appears as a chat bubble and is
   read out loud; press **Repeat** to hear it again, or **Stop speaking** to interrupt.

Under each answer you may see small buttons naming the memories it came from; press one to open
the photo or conversation. If something was never recorded, it says so plainly ("I don't have
that in my records") instead of guessing. Follow-up questions work, because it remembers the last
few turns of the conversation. **New conversation** clears the screen.

### 2.3 Looking at memories

Press **My memories** (or **Memory Timeline** in the menu) to see photos, short summaries of
conversations and who was there. Press any entry to see the photo and the transcript.

### 2.4 "Remember this for me"

At the bottom of the patient home screen, type something like *"My glasses are on the kitchen
table"* and press **Save this memory**. Ask for it later and Cognimemory will tell you where you
put them. If the sentence contains a time ("remind me at 9 tomorrow"), a reminder is created too.

### 2.5 When you are stuck

There is no way to break anything on this screen. If the microphone is unavailable, a message
asks you to allow it or to type instead. If anything looks wrong, close the window and open the
Cognimemory shortcut again, or call your caregiver.

---

## Part 3 — Using Cognimemory as a family member

Family members get their own account. Depending on the permission the caregiver gives them, they
can view the timeline, photos and audio, ask the memory questions, add tasks and send messages.

### 3.1 Creating your account

**On the same computer (web app):**

1. Open a browser and go to `http://localhost:3000`.
2. Click **Create account**.
3. Enter your name, choose a username and a password of at least 8 characters.
4. You are signed in immediately with family access. The caregiver can change your role or disable
   the account later.

**On the laptop (same computer as Cognimemory):** the caregiver creates the account for you in
**Privacy & Settings** (or from the sign-in page's **Create account**), then gives you the
username and a temporary password. Change it on first sign-in.

**From your own phone or laptop (remote):** see Part 4.

### 3.2 What you can do

| Page | What it shows | What you can do |
|---|---|---|
| Overview | Today at a glance: recent events, open reminders, people seen | Nothing to edit — it is a summary |
| Memory Timeline | Every recorded event with photos, transcripts and citations | Filter by person or day, open details |
| Ask Memory | Ask a question in plain language | Type or speak a question; read the evidence behind the answer |
| People | Everyone the patient knows | See relationship and last visit; the caregiver renames |
| Photos / Audio | Original files, never altered by AI | Open, download (if allowed), play |
| Tasks | Reminders and to-dos | Add a task, acknowledge one |
| Family Messages | A private group thread | Post a message; a message containing "remind me…" becomes a task |
| Daily Memory Book | A printable summary of the day | Print or save as PDF |

### 3.3 Asking good questions

Cognimemory answers from what it actually recorded, so specific questions work best:

- Good: *"Who visited on Tuesday?"*, *"What did we talk about after lunch?"*, *"Where did I leave
  my keys?"*
- Less useful: *"What happened in my life?"* — too broad for a short answer.

Every answer shows its sources. Click a citation to see the photo or the transcript it came from.
If you see "I don't have that memory", the answer is genuinely not in the records — do not treat it
as a failure.

### 3.4 Staying in touch

Use **Family Messages** for short updates: *"I'll visit Sunday at 3"*, *"She had a good morning"*.
Messages can be turned into reminders: write *"remind me to call Mum at 6pm"* and the task appears
in the Tasks page with a notification at that time.

---

## Part 4 — Connecting family from other devices (remote access)

Everything above works on the home computer. To let relatives use it from their own phones or
laptops, the caregiver has two options.

### 4.1 Same Wi-Fi network (simplest)

1. On the caregiver's computer, find the local address shown in **Settings → Network** (for
   example `http://192.168.1.20:3000`).
2. Family members on the same Wi-Fi open that address in a browser and sign in.
3. For camera and microphone to work, the connection must be HTTPS. See section 4.3.

### 4.2 Over the internet with a secure tunnel

This makes the app reachable from anywhere without opening ports on your router.

1. Install `cloudflared` on the caregiver's computer.
2. Run: `cloudflared tunnel --url http://localhost:3000`.
3. Copy the `https://…trycloudflare.com` address it prints and share it with family.
4. Family members open that link, click **Create account** and sign in.

For a permanent address, create a named tunnel in the Cloudflare dashboard and point a hostname at
it. Treat the tunnel link like a house key: only share it with people you trust, and turn it off
when you are not using it.

### 4.3 Local HTTPS (needed for camera and microphone)

Browsers only allow camera and microphone on `localhost` or on HTTPS. To use those features from a
phone on the same network, generate a local certificate (for example with `mkcert`) and run the web
app behind HTTPS. The browser on the laptop itself uses `localhost`, which browsers treat as
secure, so the camera and microphone work there without a certificate. For the phone sensor
specifically, Cognimemory already runs its own HTTPS server on port 8771 with an automatically
generated certificate (see Part 5).

### 4.4 What family members can and cannot do

| Role | Can | Cannot |
|---|---|---|
| Administrator | Everything, including users and privacy settings | — |
| Family | View timeline, photos, audio; ask; add tasks; share media | Change privacy, delete memories, manage users |
| Read-only | View timeline and photos | Ask, add tasks, see audio |
| Patient | Ask, view timeline and photos | See settings or family messages |

If someone's access is wrong, the administrator changes their role or disables the account in
**Family → Members**. Disabling takes effect immediately; it does not delete their messages.

---

## Part 5 — Using a phone as the room sensor (instead of an ESP32)

You do not need dedicated hardware. An old phone can act as the camera and microphone, sending
what it sees and hears to Cognimemory. It is the same idea as an ESP32 board, but the phone already
has a camera, a microphone, a battery, a screen and Wi-Fi. This part describes the pairing system
that is actually built (see `PAIRING.md` for the technical details).

### 5.1 What you need

1. A phone with a modern browser (Android Chrome, iPhone Safari) and a charger.
2. The phone and the computer on the same Wi-Fi (for the simple mode).
3. Nothing else — there is no device key to type and no app to install.

### 5.2 Pairing the phone (same Wi-Fi)

1. On the computer, open **Device & Models** (`http://localhost:3000/device`).
2. Choose **Same Wi-Fi** and click **Add device**. A QR code appears, valid for 5 minutes.
3. On the phone, connect to the same Wi-Fi, then scan the QR code with the camera app.
   The phone opens a page at `https://<computer-address>:8771/pair`.
4. The phone warns that the connection is not private. This is the computer's own certificate.
   Tap **Show Details → visit this website**. On an iPhone, also go to
   **Settings → General → About → Certificate Trust Settings** and enable full trust for
   "Cognimemory", otherwise Safari will refuse camera and microphone access.
5. The page shows the computer's name and a **Pair this phone** button. Tap it.
6. On the computer the screen changes to **"Device detected — approve it"**. Check the phone name
   and press **Approve**.
7. The phone shows **Paired ✓** with a camera preview. It is now in the device list.

If the phone cannot open the page, check that both devices are on the same Wi-Fi and that Windows
Firewall allowed Python (the first connection may show a Windows prompt — click **Allow**).

### 5.3 Capturing photos and voice notes

- **Photo** — takes a picture with the rear camera and uploads it. Progress is shown, and the
  last successful upload appears under the buttons.
- **Hold to talk** — records while you hold the button, then uploads the voice note when you let
  go. The note goes through the normal transcription pipeline.
- Both appear in the laptop's **Photos**, **Audio** and **Timeline** pages.

Uploads are only reported as successful after the backend confirms them. Duplicate photos are
detected and not stored twice.

### 5.4 Remote phones (different network)

1. On the computer, start a tunnel: `cloudflared tunnel --url http://localhost:8770`.
2. Save the printed address once:
   `python -c "from comem.service import ComemService as S; s=S(start_background=False); s.store.set_setting('pairing.tunnel_url','https://your-name.trycloudflare.com'); s.stop()"`
3. In **Device & Models**, choose **Remote (Cloudflare tunnel)** and click **Add device**.
4. Scan the QR code from anywhere. The flow is identical, and the tunnel provides HTTPS, so the
   camera and microphone work.

If no tunnel is configured, the app refuses with a clear message instead of inventing an address.
Quick tunnels get a new address each time they restart; update the setting when that happens.

### 5.5 Managing devices

**Device & Models** lists every paired device with its name, platform, connection mode, pairing
date and last upload. Use **Disconnect** to revoke it — its very next upload is rejected. If a
phone is lost, revoke it there.

### 5.6 Keeping the phone running as a sensor

- Keep it plugged in and the screen on while the capture page is open; a locked screen stops the
  camera.
- Add the page to the home screen so it opens like an app.
- Put it on a stand at eye level, facing the room — faces are recognised much better from the
  front than from below.
- **Privacy:** a phone sensor is still a camera in the room. Decide together where it points, and
  cover it when it should not see.

### 5.7 Phone versus ESP32

| | Old phone | ESP32 board |
|---|---|---|
| Camera and microphone | Already built in | Must be bought and wired |
| Setup | Scan a QR code | Flash firmware, solder sensors |
| Power | USB charger | USB charger or battery |
| Cost | Free if you have an old phone | Board plus sensors |
| Displays the patient screen | Yes | No |
| Always-on reliability | Needs the screen kept on | More robust once flashed |

For most families the phone is the fastest way to start; an ESP32 makes sense later for a
permanent, headless sensor in a fixed spot.

---

## Part 6 — Everyday routines

**Morning:** the patient opens the app and sees today's reminders. The caregiver checks Overview
to confirm the overnight worker ran and models are loaded.

**During the day:** visitors are recognised and conversations summarised automatically. Photos the
family takes with the phone (or with the web app's camera button) are added to the timeline.

**Evening:** open **Daily Memory Book** and read the day's summary together. Print it if the
patient likes paper.

**Weekly:** the caregiver reviews **Insights** for patterns (repeat questions, missed reminders,
unusual quiet periods) and adjusts reminders or shares a short update with family.

**Monthly:** export a backup from **Privacy & Settings → Export** and store it on an external drive.

---

## Part 7 — Troubleshooting

| Symptom | Likely cause | What to do |
|---|---|---|
| "Invalid username or password" | Typo, or account disabled | Check spelling; ask the administrator to reset the password |
| Answers say "I don't have that memory" | The event was never recorded, or auto-delete removed it | Check the timeline; raise the retention period in Privacy settings |
| The microphone button does nothing | Browser blocked the microphone, or no HTTPS | Allow microphone permission; use `localhost` or HTTPS |
| The camera preview is black | Camera in use by another app, or permission denied | Close other apps, allow camera access, retry |
| Reminders do not appear | The Cognimemory window was closed, so the app was not running | Open the Cognimemory shortcut again; reminders are shown on the patient home screen |
| The app is slow or the fan is loud | Background models running while you work | Let processing finish; close other heavy apps |
| Ask Memory says "Language model offline" | Ollama is not running | Start Ollama from the Start Menu; run `ollama pull lfm3-omni` once if it is missing |
| Family cannot connect remotely | Tunnel stopped, or wrong link | Restart `cloudflared`, share the new link |
| Phone shows "This Connection Is Not Private" | Self-signed certificate, not yet accepted | Tap **Show Details → visit this website**; on iPhone enable full trust in Certificate Trust Settings |
| Phone page says "This pairing code is not valid" | QR expired or already used | Press **New code** on the laptop and scan again |
| Phone shows "Can't connect" | Phone and laptop on different Wi-Fi, or firewall blocking | Same Wi-Fi; allow Python through Windows Firewall; check the address in the QR |
| Phone says "This phone was disconnected" | The device was revoked on the laptop | Pair it again with a new QR code |
| Remote mode says "no Cloudflare tunnel is configured" | No tunnel address stored | Start `cloudflared` and save the address as described in Part 5.4 |

### Reinstalling without losing data

**Updating:** close Cognimemory and run `update.bat`. It backs up the database before applying
any migrations, updates the dependencies, rebuilds the web app and reports what changed. Your
database, photos and voice notes are kept.

**Uninstalling:** run `uninstall.bat`. It asks before removing the Python environment or the
dependencies, and it never deletes your memories. To erase everything as well, delete
`%LOCALAPPDATA%\Cognimemory\data` yourself — this cannot be undone.

---

## Part 8 — Quick reference

- **Admin password file:** `%LOCALAPPDATA%\Cognimemory\data\admin_credentials.txt`.
  Read it once, store it safely, then change the password in Privacy & Settings.
- **Web app:** open the **Cognimemory** shortcut, or `http://localhost:3000` while it is running.
- **Demo accounts:** `lakshmi`, `anu`, `rahul`, `meera` — password `Demo1234!`.
- **Logs:** the `logs` folder inside the `Cognimemory` folder (`backend.log`, `frontend.log`).
- **Diagnose / stop:** `diagnose.bat` writes a health report; `stop.bat` stops the servers.
- **Phone pairing:** `http://localhost:3000/device` → **Add device**; the phone opens
  `https://<computer-address>:8771/pair`.
- **API docs (for developers):** `http://127.0.0.1:8770/api/docs`.
- **Data location:** the `data` folder in your user profile — separate from the program files.
- **Backups:** Privacy & Settings → Export, monthly, to an external drive.
- **Exit completely:** close the Cognimemory window.
