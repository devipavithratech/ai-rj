# Arffy AI-RJ: End-User & Listener Guide

Welcome to the **Arffy AI-RJ** User Guide. This document provides complete instructions for listeners, station producers, testers, and reviewers on how to tune into the live broadcast, use the web player, submit listener requests and dedications, moderate them in the admin console, and monitor station health.

> The station must be running first. A developer starts it with `./airj start` (Windows PowerShell: `.\airj.ps1 start`); see [the developer setup guide](../developer-guide/SETUP.md).

---

## 1. Quick Access Summary

| Component | URL / Location | Description |
|---|---|---|
| **Web Player** | [http://localhost/](http://localhost/) | Listener player: now playing, "RJ is talking" indicator, recently played, request form, AI disclosure |
| **Admin Console** | [http://localhost/admin.html](http://localhost/admin.html) | Producer console: live monitor, script review, request moderation, content, analytics, audit |
| **Direct MP3 Stream** | [http://localhost:8000/live.mp3](http://localhost:8000/live.mp3) | Direct audio stream for browsers, mobile devices, and media players (VLC, Winamp, etc.) |
| **AAC Stream** | [http://localhost:8000/live.aac](http://localhost:8000/live.aac) | Lower-bandwidth AAC-LC 64 kbps mount (when `AAC_ENABLED=true`, the default) |
| **HLS Stream** | [http://localhost/hls/live.m3u8](http://localhost/hls/live.m3u8) | HLS playlist served by the web edge; the player prefers it and falls back to MP3 |
| **Playlist files** | [http://localhost/listen.m3u](http://localhost/listen.m3u) · `/listen.pls` · `/listen.xspf` | Open in VLC, iTunes, Winamp or a car/smart-speaker app; they point at the station's streams |
| **Icecast Server Status** | [http://localhost:8000/](http://localhost:8000/) | Live Icecast mount point details, bitrates, and listener counts |
| **Station Dashboard (Grafana)** | [http://localhost:3000/](http://localhost:3000/) | Charts of buffer, AI voice/script speed and errors, listeners and loudness (on the station machine only; sign in as `admin` with the password your administrator gives you) |
| **LAN Broadcast URL** | `http://<YOUR-IP>:8000/live.mp3` | Listen from phones, tablets, or teammates on the same local network / Wi-Fi |

**Ports.** The web player and admin console are served by nginx on port **80**. If your administrator changed `WEB_PORT` (for example to `8081`), use `http://localhost:8081/` instead. Port 3000 is the Grafana dashboard. Developers running the hot-reload dev server (`./airj web`) use the port set in `AIRJ_WEB_PORT`, for example **`http://localhost:3001/`**. The old `/player.html` link still works and redirects to the player.

---

## 2. Tuning In via the Web Player

Open **`http://localhost/`** in your browser and press **▶ Play**.

### Web Player Interface

![Web Player UI](screenshots/web_player_ui.png)

*The screenshot shows an earlier version of the player. The layout is the same, but some panels have changed (see below).*

#### Web Player Features:
1. **Station header and LIVE badge**: Station name and a LIVE badge. If the connection to the station drops, the header shows **(offline)**.
2. **Now Playing card**: Current song title, artist and album art, pushed live from the station (no page refresh needed). During a spoken segment, the card shows **"On-air break"** with the host name. When a song has no artwork, a generated cover is shown instead.
3. **"RJ is talking (AI voice)" indicator**: Lights up whenever the AI host is speaking (intros, breaks, weather, dedications, announcements).
4. **Controls**: Play/pause, volume slider, and a **Share** button. Share opens your device's share sheet. If your device has no share sheet, it copies the station link; if it can't copy either, it shows the link for you to copy. On iPhone and iPad there is no volume slider, because Safari only allows the hardware volume buttons.
5. **Recently played**: The last 10 items, newest first, with their air time. Spoken items carry a label such as *RJ intro*, *Weather & time*, *Dedication* or *Announcement*.
6. **Send a request or dedication**: The listener request form, plus **Or record a voice note** (see [Section 4](#4-submitting-listener-requests--dedications)).
7. **AI disclosure**: A notice that the host is an AI voice.
8. **Lock screen and headphone controls**: On phones, the song title, album art and play/pause appear on the lock screen and respond to headphone buttons.
9. **Install as an app**: The player is an installable web app (PWA). Use your browser's *Install* / *Add to Home Screen* option.

**Streaming.** The player uses the HLS stream when available and falls back to the MP3 stream automatically. Under the developer dev server only MP3 is available, which is expected.

**Listening statistics.** While you listen, the player sends anonymous listening events (start, a heartbeat every minute, pause, stop) so the station can see how long people listen. No name, IP address or full browser string is stored. If your browser sends *Do Not Track* or *Global Privacy Control*, nothing is sent.

---

## 3. Direct Streaming & Media Players

If you prefer listening through your favorite native media player:

1. Open **VLC Media Player**.
2. Press `Ctrl + N` (or select *Media -> Open Network Stream*).
3. Paste the URL:
   ```text
   http://localhost:8000/live.mp3
   ```
   (or `http://localhost:8000/live.aac` for the lower-bandwidth AAC stream)

   You can also download `http://localhost/listen.m3u` (or `.pls` / `.xspf`) and open it with the player. The playlist lists every stream format, so the player can switch if one is unavailable.
4. Click **Play**.

### Icecast Stream Status Page

![Icecast Status](screenshots/icecast_stream_status.png)

When navigating to `http://localhost:8000/`, you can inspect:
- Mount points `/live.mp3` (and `/live.aac` when enabled)
- Bitrate and audio format of each mount
- Connected listener counts
- Real-time track title and artist metadata

---

## 4. Submitting Listener Requests & Dedications

The AI Radio Jockey reads listener messages on air: birthday wishes, song dedications, shout-outs and song requests.

### Dedication Pipeline

![Listener Dedication Workflow](screenshots/listener_dedication_workflow.png)

### Step-by-Step Submission (Web Player)

1. Open the web player at **`http://localhost/`**.
2. Scroll to **Send a request or dedication**.
3. Fill in:
   - **Your first name**
   - **Song (optional)**: a song you would like to hear
   - **Message** (up to 280 characters): for example *"Happy birthday to my sister Anu!"*. Do not include phone numbers or addresses.

   A message, a song, or both is required.
4. Tick the consent box (*"The RJ may read my first name and message on air…"*). Requests cannot be sent without it.
5. If the station has the anti-spam check switched on, complete it (a Cloudflare box under the form). Each check works for one submission only; it resets after you press **Send**.
6. Press **Send**. You will see *"Thanks! Our team will check it before it goes on air."*

Every message is checked by a person before it can be read on air. Requests are rate-limited per listener, so sending many in a row will be refused for a short while.

### Recording a Voice Note

Under the form, **Or record a voice note (up to 20 s)** lets you send your message in your own voice:

1. Fill in your first name (and a song, if you like) in the form above.
2. Press **Record**. Allow microphone access when the browser asks.
3. Speak for 2–20 seconds, then press **■ Stop**. Listen to the preview; press **Record again** to retry.
4. Tick the consent box. Your recording can only be played on air if you agree.
5. If the anti-spam check is shown above, complete it first.
6. Press **Send voice note**.

The microphone is switched off as soon as recording stops. Voice notes are moderated like written messages before anything airs.

### What Happens Next
1. Your request is saved as **pending**. Personal details such as phone numbers, emails and addresses are removed automatically, and the message is screened for unsafe content.
2. A producer reviews it in the **Admin Console → Requests** tab and approves, edits, or rejects it ([Section 5](#5-admin-console-for-producers--moderators)). Messages that suggest a listener may be in distress are raised as **Escalations** and cannot be approved until a producer resolves them.
3. At air time, the approved message is screened once more. It is then read during the next **dedication** slot or show segment:
   > *"We have a special shout-out from Pavithra wishing Anna a very happy birthday! Here is the next track for you!"*
4. A requested song is matched against the music library and, if found, played. The request is then marked **aired**.

Listener requests and voice notes are deleted automatically after 30 days (configurable by the station administrator).

### Testing Without the Web Player (Developers)
For offline tests the station still reads a file of pre-approved requests. Run this from the repository root:

- **Windows PowerShell**:
  ```powershell
  Add-Content ai-rj-poc-implementation-assets\architecture\station-orchestrator-poc\ai_rj_station\data\requests.jsonl '{"name":"Pavithra","message":"Happy birthday Anna! Wishing you an amazing year ahead!","status":"approved"}'
  ```

- **Linux / macOS / Git Bash**:
  ```bash
  echo '{"name":"Pavithra","message":"Happy birthday Anna! Wishing you an amazing year ahead!","status":"approved"}' >> ai-rj-poc-implementation-assets/architecture/station-orchestrator-poc/ai_rj_station/data/requests.jsonl
  ```

Entries in this file skip human moderation, so use it for testing only.

---

## 5. Admin Console (for Producers & Moderators)

Open **`http://localhost/admin.html`** and sign in with the **email and password** of your admin
account. A Super Admin creates your account and gives you a temporary password; the console then
asks you to choose your own before you can continue. Every action is recorded in the audit log
under your email.

- **Change password**: button at the top right, at any time. Your other browsers are signed out.
- **Signed out automatically** after 12 hours without activity, or 24 hours after signing in.
- **Locked out** after 5 wrong passwords in a row, for 15 minutes. A Super Admin can unlock you sooner
  (**Users** tab), or reset your password if you forgot it.
- **Emergency admin token**: the link under the sign-in form lets an administrator sign in with the
  station's `ADMIN_TOKEN` if no account works. It acts as Super Admin and may be switched off.

### What each role can do

You see only the tabs and buttons your role allows.

| Role | Can do |
|---|---|
| **Super Admin** | Everything, including the **Users** tab (create accounts, change roles, reset passwords, unlock, deactivate), the audit log and the privacy purge |
| **Program Manager** | Content (programs, personas, voices, clocks), persona versions, Library uploads; can view status, scripts, requests and analytics |
| **Content Approver / Live Operator** | Script review, listener requests, escalations and the Live controls (safe mode, mute, skip, urgent announcement, emergency jingle, dump/re-arm); can view content, library and analytics |
| **Viewer** | Read-only: status, scripts, requests, content, library and analytics |

Listeners never need an account: the player at `http://localhost/` is open to everyone.

| Tab | What you can do |
|---|---|
| **Live** | Watch the buffer, now playing and upcoming queue (refreshes every 5 s). Use the station controls (**Safe mode**, **Mute RJ**, **Skip**, **Emergency jingle**, **Urgent announcement**) and the live-input **Dump** / **Re-arm** buttons. See [Section 5.1](#51-live-tab-controls) |
| **Script review** | For programs that require approval: listen to each AI script, then approve, edit (re-voiced word for word), reject, or regenerate with feedback. The tab label shows how many are waiting |
| **Requests** | Moderate listener requests: see moderation flags, then approve, edit or reject |
| **Escalations** | Review sensitive messages flagged for care and mark them resolved |
| **Content** | Edit programs, personas, clocks and voices (YAML) with validation, history and backup. The **Persona versions & A/B** panel lets you try a new version of a host's persona. See [Section 5.3](#53-persona-versions-and-ab-tests) |
| **Library & clocks** | Browse the music library (licence flags and **Analysis** status), **Upload tracks**, edit clocks in the drag-and-drop **Clock editor**, and see the upcoming clock slots. See [Section 5.2](#52-library-uploads-and-the-clock-editor) |
| **Users** (Super Admin) | Add admin accounts with a role and a temporary password, change roles, reset passwords, unlock, sign someone out everywhere, deactivate / reactivate. The last active Super Admin cannot be removed |
| **Analytics** | Current, peak and average listeners, listener-hours, **Avg listening session**, **Total listening time (player)**, **Skip / drop-off rate**, the **Player sessions** panel (by client), top requests, and usage/cost (**TTS characters**, **LLM tokens (in + out)**, **Stream bandwidth (est., Icecast)**, **AI cost**, plus a table by kind and provider), for a selectable period |
| **Audit & privacy** | Audit log of every admin action, consent records, and a manual listener-data purge (requests, voice notes, expired listener consents and their recordings) |

### 5.1 Live Tab Controls

| Control | What happens | When to use it |
|---|---|---|
| **Safe mode** | No AI talk at all. The station plays its safe music rotation, and RJ items already queued are removed within seconds | Something on air is wrong and you need the station "clean" immediately |
| **Mute RJ** / **Unmute RJ** | The AI keeps choosing music, jingles and produced promos, but no spoken links or segments are made. Queued RJ talk is removed. The **RJ voice** tile shows *MUTED* | The music should continue, but the host should stay quiet (e.g. during sensitive news) |
| **Skip** | Ends the current item and moves to the next one | One item should not play to the end |
| **Emergency jingle** / **Stop emergency jingle** | Plays the emergency jingle rotation until you stop it. The **Emergency jingle** tile shows its state | A technical problem needs a holding sound on air |
| **Urgent announcement** | Your text is read by the RJ as the next item | Time-critical information |
| **Dump** / **Re-arm** (row *Live input (broadcast delay N s)*) | **Dump** throws away the delayed live audio, so the last N seconds of a live caller or presenter never air, and shows a **DUMPED** chip. **Re-arm** turns live input back on after you wait the delay length | During a live segment, someone says something that must not air |

Each switch asks for confirmation before it turns on, and every action is written to the audit log with your name.

### 5.2 Library Uploads and the Clock Editor

**Uploading tracks** (*Library & clocks → Upload tracks*):
1. Drag audio files onto the drop zone, or click it to choose files.
2. Fill in title, artist and the other details. Enter the **licence** reference and its expiry date.
3. Press **Upload**. A progress bar shows the transfer.

The track appears in the library straight away with **Analysis**: *analysing*. It changes to *done* once loudness, tempo, intro and outro have been measured. A track without a licence reference is not scheduled unless you tick **Schedule even without a licence reference**.

**Editing a clock** (*Library & clocks → Clock editor*):
1. Pick a clock (or **New clock**).
2. Drag slots by the ⠿ handle, or use ↑ ↓ to reorder them and ✕ to remove one. Use **Add slot** to add one and choose its kind and category.
3. Press **Validate** to check it, then **Save clock**. **Revert** discards your changes.

Saved clocks keep a history backup, like edits in the Content tab. Which clock plays in which daypart is still set in the Content tab (`schedule.yaml`).

### 5.3 Persona Versions and A/B Tests

*Content → Persona versions & A/B* lets you change how a host sounds without risking the whole station:

1. Find the host (for example RJ Nila) and press **New version from this** on the version to start from. You can add a note first, such as *"calmer night tone"*.
2. Press **Edit** on the new version and change its wording, catchphrases or tone in the editor.
3. Under **Programs**, pick a program and choose:
   - **Base version**: the host's original persona.
   - **One version**: every new script in that program uses the version you pick.
   - **A/B split**: new scripts are shared between versions by the weights you enter (for example 50 / 50).
4. Press **Apply**. The change applies to the next script written; nothing restarts.
5. Watch the **A/B results** table: for each version it shows how many segments were written, aired, rejected and flagged by moderation, with average words and length. Press **Refresh** to update it.

Every change is saved in the content history and the audit log.

---

## 6. Station Programming Schedule & Clock

AI-RJ follows a broadcast **format clock**. By default (`CLOCK_SOURCE=auto`), the clock comes from the YAML files in `content/clocks/` and the program schedule in `content/programs.yaml`. The clock changes by daypart and can include spoken slots such as station IDs, jingles, weather & time, trivia, dedications, back-announces, promos, AI disclosures and long-form shows.

What listeners hear in each spoken slot:

| Slot | Length | Notes |
|---|---|---|
| Weather & time | 20–40 s | Never states weather the station could not fetch |
| Dedication | 15–30 s | Only approved requests; skipped when there are none |
| Back-announce | 5–10 s | Names the previous and next song, spoken over the end of the previous song when it has a long enough outro |
| News brief | 45–90 s | 3–5 attributed headlines, exactly at :00 and :30. Off unless the station enables it |
| Station ID | 3–8 s | A produced jingle |
| Promo | ~20 s | A produced house promo from the promo pool, or a sponsor read. A paid sponsor read always starts with *"Sponsored by <name>."* and shows as **Sponsored: <name>** in now playing |

Every spoken segment is checked automatically for loudness, clipping, silence and length before it airs. A segment that fails is replaced by music. The whole station output is kept at about -15 LUFS, a steady broadcast level, including while emergency jingles cover a silence.

The simplest built-in pattern (used when `CLOCK_SOURCE=pattern`) is `CLOCK_PATTERN=link,plain,break,plain,plain`:

| Slot | On-Air Content | Audio Mixing Behavior |
|---|---|---|
| **`link`** | Song with RJ Talk-over Intro | Music volume ducks by -14 dB during the instrumental intro while RJ Nila speaks, then smoothly swells back to 100%. |
| **`plain`** | Song Only | Full song loudness-normalized to `-16 LUFS` broadcast standard. |
| **`break`** | Station ID Break + Next Song | RJ Nila announces station time, current weather, listener dedications, and introduces the next song. |

---

## 7. Live Station Monitoring via `./airj status`

Producers and administrators can monitor live stream buffer health, now-playing tracks, and container status directly from the terminal. The **Admin Console → Live** tab shows the same information in the browser.

### Terminal Status Dashboard

![CLI Dashboard](screenshots/cli_station_dashboard.png)

Run:
- **Windows PowerShell**: `.\airj.ps1 status`
- **Linux / macOS / Git Bash**: `./airj status`

The output lists every station container and its state (`docker compose ps`), then the live station status file (`data/status.json`).

### Key Telemetry Metrics:
- **`buffered_s`**: The lookahead buffer in seconds (Target: `600.0s`). If this value is ~600s, the station has 10 minutes of rendered audio queued in Liquidsoap, guaranteeing zero buffering or dead air.
- **`safe_mode`**: `false` indicates normal AI generation; `true` indicates the station is running on safe fallback audio.
- **`mute_rj`**: `true` while **Mute RJ** is on (music continues, no RJ talk).
- **`qa_failures`**: Number of rendered segments that failed the audio check and were replaced by music.
- **`storage`**: Where rendered audio is stored (`local`, or `s3` for cloud storage) and how many segments were saved there. `publish_failures` above 0 means cloud uploads are failing; the station keeps playing from local copies.
- **`now_playing`**: Currently airing track and artist.
- **`uptime_s`**: Total continuous broadcast uptime in seconds.
- **`rundown`**: A 30-minute preview of the upcoming clock slots.

---

## 8. Common Listener Issues

| Symptom | What to do |
|---|---|
| Player shows **(offline)** or "Loading…" | The station or API is not running. Ask a developer to run `./airj status`, then `./airj start` |
| Play does nothing / no sound | Check the direct stream at `http://localhost:8000/live.mp3`. If that plays, reload the player page |
| `http://localhost/` does not open | The web edge may use a different port (`WEB_PORT`). Ask your administrator for the URL |
| "You've sent a lot of requests" / "Could not send" | Rate limit reached, or the API is down. Wait a while and try again |
| Admin sign-in fails: "Invalid email or password" | Check the email and password. If you forgot the password, ask a Super Admin to reset it (**Users** tab) |
| Admin sign-in: "account is locked" | Too many wrong passwords. Wait 15 minutes or ask a Super Admin to **Unlock** you |
| Admin console says "not set up yet" | No admin account exists. A developer creates the first one with `./airj admin create` |
| A tab or button is missing in the admin console | Your role does not include it. Ask a Super Admin to change your role |
| **Record** does nothing | The browser blocked the microphone. Allow microphone access for the site and reload. Recording needs `https://` or `localhost` |
| The RJ has gone quiet but music plays | **Mute RJ** or **Safe mode** is on. Check the Live tab |
| "Please complete the anti-spam check first" | Complete the Cloudflare check under the form, then send again |
| "The anti-spam check could not load" | Your connection or a content blocker stopped it. Check your connection, allow `challenges.cloudflare.com`, and reload the page |
| "Requests are paused right now" | The station requires the anti-spam check but it isn't set up yet. Tell your administrator; try again later |
| No volume slider on iPhone / iPad | Expected: use the phone's volume buttons |
