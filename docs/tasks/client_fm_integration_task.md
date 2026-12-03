# Engineering Task – Client FM Integration (Mukil Mathi FM)

**Project:** AI Radio Jockey (AI-RJ)
**Scope:** Replace the RJ/voice component of the client's existing FM station (Mukil Mathi FM) with AI-RJ, keep their existing FM streaming flow, and run 1-hour AI-hosted programs.
**Builds on:** `docs/tasks/engineering_task.md` (ENG-001 – ENG-151). This document continues the numbering at **ENG-200** and references the earlier tasks where they are reused.
**Companion tracker:** `docs/tasks/progress.md` (add the ENG-2xx rows when work starts)
**Audience:** Tech lead / architect / dev team

---

## How to Use This Document

- Every task has a unique **Task ID** (`ENG-2xx`). The format matches `engineering_task.md`: **Objective**, **Implementation Details**, **Dependencies**, **Acceptance Criteria**.
- "Builds on" lines point to code in the current PoC. `<POC>` = `ai-rj-poc-implementation-assets/architecture/station-orchestrator-poc/ai_rj_station`.
- Anything about the client's current setup (automation software, encoder, studio-transmitter link, catalogue format) is **unknown until Discovery (ENG-200 – ENG-205) is done**. Tasks that depend on it list the options, and the choice is recorded in ENG-203.

---

## 1. Client Requirements and Short Answers

| # | Client requirement | Short answer | Tasks |
|---|---|---|---|
| R1 | How will the songs be streamed? | Songs come from the client's licensed catalogue, which we ingest into our library. The orchestrator sequences them and the playout engine (Liquidsoap) plays them, then encodes the program and sends it to **(a)** the client's existing FM chain and **(b)** optional internet streams (Icecast / HLS). In Mode B (live insert) songs continue to come from the client's own playout and we only insert the RJ segments. | ENG-220 – ENG-227 |
| R2 | Configure the AI to produce a 5-minute RJ segment for every 5-minute song (1-hour program). | A **program template** (YAML/DB) defines the hour as 6 × (song ≈ 5 min + RJ segment ≈ 5 min). The RJ segment is a **long-form, multi-part segment** (opener, main topic, listener corner, info, teaser) with a music bed. Its length is fitted to the time left in the slot so the hour ends on time. The whole hour is pre-rendered before air. | ENG-230 – ENG-239 |
| R3 | Can the AI voice be customised or changed per program? | Yes. A **voice profile** (TTS provider, voice ID, language, rate, pitch, style, lexicon, audio FX) and a **persona** are attached to each program in the program schedule. Each 1-hour program can have a different voice and persona. A custom or cloned voice needs documented consent (ENG-112, ENG-296). | ENG-240 – ENG-245 |
| R4 | Replace the existing RJ/voice component and keep the overall FM streaming flow. | AI-RJ is inserted **upstream of the client's encoder / studio-transmitter link (STL)**, so everything downstream (STL, transmitter, existing internet streams) stays the same. We support three integration modes (A full program source, B live insert, C file drop into the client's automation), choose one in Discovery, and roll out in stages: shadow → parallel → cutover, with a one-step rollback. | ENG-203, ENG-260 – ENG-265 |
| R5 | Make AI-RJ content customisable so it can be changed whenever needed. | A **content management layer** stores programs, templates, personas, voice profiles, topic packs, announcements/sponsor reads, lexicon and blocklists, with versions, approval and hot reload. Operators can edit or override any script before it airs and re-render it. | ENG-250 – ENG-258 |
| R6 | Stream the client's existing FM audio into our platform and integrate it with AI-RJ. | A **feed ingest service** pulls the client's program audio (Icecast/HTTP, HLS, SRT/RTMP, or a sound card / AoIP input). It is used as **(a)** a live source for Mode B, **(b)** the fallback source when AI-RJ has a fault, and **(c)** a monitored and recorded off-air reference. Now-playing metadata is taken from the client feed or, if missing, from audio fingerprinting. | ENG-210 – ENG-216 |

### Scope change against the original plan

`engineering_task.md` lists **"Terrestrial FM transmission"** as a v1 non-goal. That still applies: **we do not transmit**. We deliver a broadcast-ready program feed to the client's existing chain, and the client stays responsible for the transmitter, STL and their broadcast licence. The new work is meeting broadcast-grade delivery requirements: a continuous feed, accurate timing, loudness/processing compatibility and failover to the client's own source.

---

## 2. Target Architecture

```
                          ┌─────────────────────── CLIENT (Mukil Mathi FM) ───────────────────────┐
                          │  Music catalogue      Existing playout/automation     Studio console   │
                          │  (files + metadata)   (songs, ads, jingles, log)      / audio router   │
                          └──────┬──────────────────────┬───────────────────────────────┬──────────┘
                    catalogue    │            program   │ (Icecast/HLS/SRT/AoIP)         │
                    sync (ENG-221)            feed      │                                │
                                 v                      v                                │
┌──────────────────────────────── AI-RJ PLATFORM ───────────────────────────────────┐   │
│                                                                                   │   │
│  Catalogue ingest ─> Library (Postgres + object storage)                          │   │
│                                                                                   │   │
│  Feed Ingest (ENG-210) ──> recorder / monitor / fingerprint (ENG-213–215)         │   │
│        │                                                                          │   │
│        │ client_feed source                                                       │   │
│        v                                                                          │   │
│  Content Mgmt / Admin (ENG-250–258)                                               │   │
│     programs · templates · personas · voice profiles · topic packs · overrides    │   │
│        │                                                                          │   │
│        v                                                                          │   │
│  Program Scheduler (ENG-231) ─> Hour Planner (ENG-232) ─> Long-form Writer (ENG-234) │
│        ─> Guardrails ─> Voice Profile TTS (ENG-241) ─> Segment Assembler (ENG-235)  │   │
│        ─> Timing Fitter (ENG-236) ─> Hour Render + QA (ENG-237) ─> Playout queue    │   │
│                                                                                   │   │
│  Liquidsoap (ENG-222)                                                             │   │
│    [program queue] ─> [client_feed fallback] ─> [safe playlist] ─> [emergency]    │   │
│        │                                                                          │   │
│        ├──> Program output to client chain (ENG-223)  ────────────────────────────┼───┘
│        └──> Internet outputs: Icecast MP3/AAC, HLS (ENG-224)                      │
└───────────────────────────────────────────────────────────────────────────────────┘
                                 │
                                 v
          CLIENT: encoder / audio processor ─> STL ─> FM transmitter  (unchanged)
                                 └─> client's existing internet stream (unchanged)
```

### Integration modes (chosen in ENG-203)

| Mode | How it works | Client's playout during AI programs | Pros | Cons | When to pick |
|---|---|---|---|---|---|
| **A – Full program source** (recommended) | AI-RJ plays songs and RJ segments for the program hour and feeds the client's chain. The client feed is the fallback. | Idle, or switched out at the console/router | Full control of timing, ducking and talk-over; simplest to make sound good | Requires catalogue sync and a switch point in the client's chain | Default for AI-hosted program hours |
| **B – Live insert** | The client's automation keeps playing songs. We ingest their feed and switch to our RJ segment at cue points, then hand back. | Plays songs; leaves gaps / sends cue for RJ slots | Smallest change to the client's music flow | Cue sync is fragile; no talk-over on song intros; latency between systems | When the client cannot move song playout |
| **C – File drop** | We render RJ segments as audio files and deliver them into the client's automation (watch folder or API) against their log. | Plays everything, including our files | Least invasive; no change to the audio path | Depends on the automation's import features; less control over timing | Pilot, or when the client's automation supports file import |

---

## 3. End-to-End Flows

### Flow 1 – Catalogue onboarding (one-time, then incremental)
1. Client exports the catalogue (files + metadata) or gives read access to their music store (ENG-221).
2. Ingest normalises files, reads tags, analyses duration / intro / outro / loudness / energy (reuses ENG-021), and runs fingerprinting for metadata matching (ENG-214).
3. Operator reviews items without metadata and approves tracks for AI programs (licence flag per track).
4. Incremental sync runs nightly; new or removed tracks appear in the Library screen.

### Flow 2 – Program set-up (operator)
1. Operator creates a **Program** (e.g. "Morning Melodies", Mon–Fri 07:00–08:00) in the admin console.
2. Picks a **program template** (e.g. `song_talk_5x5`), a **persona**, a **voice profile**, topic packs, music rules (slot categories, language, era, mood) and announcements.
3. Previews: a sample 30 s voice clip, and a "dry-run hour" plan with timings and a script outline.
4. Submits for approval; once approved the version is published and scheduled.

### Flow 3 – Hour rendering (automated, before air)
1. At **T-60 min** the Program Scheduler starts the hour: Hour Planner builds the rundown (6 songs + 6 RJ slots) and calculates each RJ slot's target duration from the actual song lengths.
2. For each RJ slot: Context Builder → long-form writer (outline → sections) → guardrails → TTS with the program's voice profile → assembler (bed, stingers, talk-over) → timing fitter → QA.
3. At **T-30 min** the full hour is rendered. If human review is on, the scripts appear on the Script Review screen (ENG-060).
4. At **T-10 min** the hour is **locked**: items are pushed into the Liquidsoap program queue. Late edits need an explicit "re-render and replace" with a duration check.
5. Any failed segment is replaced in this order: regenerated → template script → pre-recorded generic segment → extra song (no dead air).

### Flow 4 – On air
1. At program start the source switch (ENG-225) moves output from the client feed to the AI-RJ program (Mode A), or the insert controller starts cueing (Mode B).
2. Liquidsoap plays the queue; metadata (song / RJ segment) goes to the client's RDS/now-playing endpoint and internet streams.
3. The monitor checks silence, loudness, buffer and drift every second. If there is a fault, Liquidsoap falls back to the client feed within ≤ 2 s.
4. At program end the switch hands back to the client feed on the hour boundary (±2 s).

### Flow 5 – Content change
1. Operator edits a template, topic, announcement or voice (or overrides one script).
2. The change is versioned, and approved if the content type needs approval.
3. Segments not yet rendered use the new version automatically. Already rendered but unlocked segments can be re-rendered on request. Locked segments do not change unless an operator forces it.

### Flow 6 – Client feed ingest and monitoring (continuous)
1. Feed Ingest pulls the client's program feed 24×7.
2. It is used as the live fallback source, recorded to a rolling archive (compliance / logger), checked for silence, and fingerprinted for now-playing when the client feed has no metadata.
3. An off-air receiver (if provided) is compared against our output to confirm what actually went to air.

---

## Task Index

| Section | Task IDs |
|---|---|
| A. Discovery and Client Audit | ENG-200 – ENG-205 |
| B. Client FM Audio Ingest | ENG-210 – ENG-216 |
| C. Song Streaming, Playout and Output | ENG-220 – ENG-227 |
| D. 1-Hour Program Engine (5-min song + 5-min RJ) | ENG-230 – ENG-239 |
| E. Voice Customisation per Program | ENG-240 – ENG-245 |
| F. Content Customisation (CMS) | ENG-250 – ENG-258 |
| G. RJ Replacement, Rollout and Cutover | ENG-260 – ENG-265 |
| H. Monitoring and Operations | ENG-270 – ENG-274 |
| I. Testing and Validation | ENG-280 – ENG-287 |
| J. Deployment | ENG-290 – ENG-292 |
| K. Legal and Compliance | ENG-295 – ENG-297 |
| L. Final End-to-End Acceptance | ENG-299 |

---

## A. Discovery and Client Audit

### Task A.1 (ENG-200) – Client broadcast-chain audit

- **Objective:** Document exactly how Mukil Mathi FM produces and transmits its program today.
- **Implementation Details:**
  - Site visit or remote session with the client's engineer. Capture a diagram of: music store → playout/automation software (name, version) → console/router → audio processor → encoder → STL → transmitter; plus their internet stream (server type, mount, codec, bitrate).
  - Record: audio interfaces (analog, AES/EBU, AES67/Dante/Livewire, USB), sample rate, available spare inputs/outputs, network access rules, where an extra source can be switched in.
  - Record: how the current RJ works (live mic, voice-tracking in the automation, pre-recorded), how breaks/ads/jingles are scheduled (log format), RDS / now-playing metadata path.
  - Record: languages, program grid (which hours will be AI-hosted), loudness/processing targets, legal ID requirements.
- **Dependencies:** —
- **Acceptance Criteria:** Signed-off "Client Broadcast Chain" document with diagram, interface list and contacts; all open questions in Appendix A answered or assigned an owner.

### Task A.2 (ENG-201) – Client feed access and sample capture

- **Objective:** Get technical access to the client's program audio and confirm we can receive it reliably.
- **Implementation Details:** Get the stream URL/credentials (Icecast/SHOUTcast/HLS) or agree an SRT/RTMP push or a hardware input. Capture 24 h of audio + metadata; measure uptime, drop-outs, latency against off-air, codec and loudness.
- **Dependencies:** ENG-200.
- **Acceptance Criteria:** 24 h capture stored; report with uptime %, drop-out count, average latency and metadata availability.

### Task A.3 (ENG-202) – Catalogue and automation export audit

- **Objective:** Confirm how we can obtain the client's songs and schedule data.
- **Implementation Details:** Check file formats, tag quality, catalogue size, licence metadata; automation export/import options (log files, watch folders, REST API, database access); whether the automation can import our files (needed for Mode C) or give cue signals (needed for Mode B).
- **Dependencies:** ENG-200.
- **Acceptance Criteria:** Audit report with catalogue stats (track count, % with usable tags) and a yes/no matrix of automation capabilities.

### Task A.4 (ENG-203) – Integration mode decision (ADR)

- **Objective:** Choose Mode A, B or C (Section 2) and the exact switch point in the client chain.
- **Implementation Details:** Architecture Decision Record covering mode, transport for program output (Icecast pull, SRT push, AoIP, sound card), transport for client feed ingest, failover owner (our Liquidsoap vs the client's switcher/silence detector), metadata path, and the latency budget.
- **Dependencies:** ENG-200, ENG-201, ENG-202.
- **Acceptance Criteria:** ADR approved by the client's engineer and our tech lead; downstream tasks (ENG-223, ENG-225, ENG-261) updated with the chosen option.

### Task A.5 (ENG-204) – Program format brief

- **Objective:** Agree what each 1-hour AI program should sound like.
- **Implementation Details:** For each AI-hosted program: name, slot, language(s), audience, persona, voice preference, music rules, recurring features (dedications, trivia, weather, local news, sponsor reads), mandatory announcements (station ID, AI disclosure), and the song/talk ratio (default 5 min / 5 min). Produces the first program templates for ENG-230.
- **Dependencies:** ENG-200, ENG-010 (Persona Bible).
- **Acceptance Criteria:** Approved brief per program; at least one program fully specified for the pilot.

### Task A.6 (ENG-205) – Acceptance criteria and SLA with client

- **Objective:** Agree measurable go-live criteria.
- **Implementation Details:** Dead air (target: 0 s per program hour beyond 2 s fallback), hour timing accuracy (±2 s at the hour boundary), loudness target and true peak, failover time, content rejection rate, and support hours/escalation contacts.
- **Dependencies:** ENG-204.
- **Acceptance Criteria:** Signed SLA/acceptance sheet used by ENG-299.

---

## B. Client FM Audio Ingest

### Task B.1 (ENG-210) – Feed Ingest service

- **Objective:** Pull the client's program audio into our platform 24×7.
- **Implementation Details:**
  - Liquidsoap input chosen in ENG-203:
    ```liquidsoap
    # Pull (Icecast/SHOUTcast/HTTP)
    client_feed = input.http(id="client_feed", buffer=5., max=20., env_or("CLIENT_FEED_URL", ""))
    # or: client pushes to us
    # client_feed = input.harbor(id="client_feed", port=8005, password=client_pw, "client")
    # or: SRT
    # client_feed = input.srt(id="client_feed", port=9000)
    ```
  - HLS input via `input.ffmpeg` if the client only offers HLS; hardware input via `input.alsa` / AoIP bridge if the feed is analog/AES.
  - Config in `.env` / ConfigMap: `CLIENT_FEED_URL`, `CLIENT_FEED_MODE`, credentials in Secret.
  - Reconnect with back-off; feed state (`up`/`down`, last audio time) exposed via telnet/HTTP for the orchestrator and monitoring.
- **Builds on:** `<POC>/liquidsoap/station.liq` (single queue + safe playlist).
- **Dependencies:** ENG-201, ENG-203, ENG-038.
- **Acceptance Criteria:** Feed received for 72 h with automatic reconnect after a forced disconnect in ≤ 10 s; feed state visible in `status.json`/metrics.

### Task B.2 (ENG-211) – Feed normalisation and processing chain

- **Objective:** Make the client feed level-compatible with AI-RJ content so switching between them is not audible.
- **Implementation Details:** Resample to the house format (44.1 or 48 kHz stereo, set in ENG-203); loudness align to the program target (e.g. -16 LUFS internet / client's FM target); optional `blank.strip` handling; no double-processing if the client's processor is downstream (agree in ENG-203).
- **Dependencies:** ENG-210.
- **Acceptance Criteria:** Switching between client feed and AI-RJ content changes integrated loudness by ≤ 1 LU.

### Task B.3 (ENG-212) – Client feed as live fallback source

- **Objective:** If the AI-RJ program fails, air goes back to the client's normal program instead of a generic safe playlist.
- **Implementation Details:** Fallback order `[program_queue, client_feed, safe, emergency_jingle]`; `track_sensitive=false` only for the client feed switch so a fault switches within 2 s; crossfade 1–2 s on switch; log every switch with reason.
- **Dependencies:** ENG-210, ENG-222.
- **Acceptance Criteria:** Killing the orchestrator and emptying the queue switches air to the client feed in ≤ 2 s; restoring it switches back at the next item boundary.

### Task B.4 (ENG-213) – Off-air recorder / logger

- **Objective:** Keep a record of what went to air for compliance and dispute resolution.
- **Implementation Details:** Record both the client feed and our program output in hourly files (e.g. `output.file` with `%mp3(bitrate=64)` or Opus), retention configurable (default 90 days, confirm local regulatory requirement in ENG-297); index by hour in the admin.
- **Dependencies:** ENG-210, ENG-223.
- **Acceptance Criteria:** Any hour in the retention window can be found and played from the admin console within 3 clicks.

### Task B.5 (ENG-214) – Now-playing detection (metadata + fingerprint)

- **Objective:** Know which song is playing on the client feed even when it carries no metadata.
- **Implementation Details:** Use ICY / HLS / automation metadata where available. Otherwise fingerprint the client catalogue at ingest (Chromaprint / AcoustID-style local index) and match the live feed in 10 s windows. Writes `client_now_playing` events.
- **Dependencies:** ENG-210, ENG-221.
- **Acceptance Criteria:** ≥ 95 % correct song identification on a 24 h capture of the client feed (catalogue songs only).

### Task B.6 (ENG-215) – Feed health monitoring

- **Objective:** Alert before the client feed problem becomes an on-air problem.
- **Implementation Details:** Metrics: feed up/down, seconds since last audio, silence > N s, loudness, drop-outs/hour; alerts to the on-call channel (reuses ENG-065).
- **Dependencies:** ENG-210, ENG-270.
- **Acceptance Criteria:** A simulated feed loss and a 10 s silence each raise an alert within 30 s.

### Task B.7 (ENG-216) – Mode B cue detection (only if Mode B is chosen)

- **Objective:** Know exactly when to insert an RJ segment into the client's flow.
- **Implementation Details:** Cue sources in preference order: automation API/log events → metadata change (song end) → fingerprint-predicted end (`song start + duration`) → silence detection. Insert controller switches to the RJ segment and back to the client feed on completion. Handle client feed latency against our clock.
- **Dependencies:** ENG-203, ENG-214.
- **Acceptance Criteria:** Over 50 inserts, the gap/overlap at both switch points is ≤ 500 ms in ≥ 95 % of cases.

---

## C. Song Streaming, Playout and Output

### Task C.1 (ENG-220) – House audio format and loudness standard

- **Objective:** One audio standard for everything that goes to air.
- **Implementation Details:** Define sample rate, bit depth, channels, integrated loudness and true-peak targets for songs, RJ segments and beds, matched to the client's processor (ENG-200). Update `rj_poc.FINAL_LUFS` / `VOICE_LUFS` to read from config instead of constants.
- **Builds on:** `<POC>/orchestrator/rj_poc.py` (`FINAL_LUFS`, `VOICE_LUFS`, `normalize_music`).
- **Dependencies:** ENG-200.
- **Acceptance Criteria:** Standard documented; audio QA (ENG-283) checks every rendered item against it.

### Task C.2 (ENG-221) – Client catalogue sync

- **Objective:** Get the client's songs into the AI-RJ library and keep them in sync.
- **Implementation Details:**
  - Connectors: bulk upload, SFTP/S3 sync, or read-only network share, chosen in ENG-202.
  - Map client metadata (title, artist, album, language, year, genre, client track ID) to `tracks`; add `source='client'`, `client_track_id`, `licence_ok`.
  - Analysis pipeline from ENG-021 (duration, intro/outro, loudness, energy) + fingerprint (ENG-214).
  - Nightly incremental sync; removed tracks marked inactive, never deleted while queued.
- **Builds on:** `<POC>/orchestrator/library.py` (`scan_library`, JSON sidecars).
- **Dependencies:** ENG-202, ENG-020, ENG-021.
- **Acceptance Criteria:** Full catalogue imported; re-running sync is idempotent; a track added on the client side appears in the library after the next sync.

### Task C.3 (ENG-222) – Liquidsoap program source graph

- **Objective:** Extend the playout script for program hours, client fallback and outputs.
- **Implementation Details:**
  ```liquidsoap
  program   = request.queue(id="program")                 # AI-RJ hour items
  safe      = playlist(id="safe", mode="randomize", reload_mode="watch", safe_dir)
  emergency = single(env_or("EMERGENCY_FILE", "/data/safe/emergency.mp3"))
  on_air    = fallback(id="on_air", track_sensitive=false,
                       transitions=[xfade, xfade, xfade, xfade],
                       [program, client_feed, safe, emergency])
  on_air    = mksafe(on_air)
  ```
  - Program-hour gate: outside AI program hours the `program` queue is empty and air = client feed (Mode A only).
  - Metadata `rj_kind`, `program_id`, `segment_id` on every item; telnet commands for queue status and skip.
- **Builds on:** `<POC>/liquidsoap/station.liq`, `<POC>/orchestrator/playout.py`.
- **Dependencies:** ENG-210, ENG-212, ENG-038.
- **Acceptance Criteria:** Source switches work as specified in ENG-212; outside program hours air output equals the client feed.

### Task C.4 (ENG-223) – Program output to the client's FM chain

- **Objective:** Deliver the AI-RJ program into the client's existing chain without changing anything downstream.
- **Implementation Details:** Output option chosen in ENG-203:
  - **Icecast/SHOUTcast mount** that the client's encoder/switcher pulls (`output.icecast`, high bitrate or FLAC/Opus for contribution quality);
  - **SRT push** (`output.srt`) to the client's receiver, with latency setting;
  - **AoIP / sound card** output via a small on-site edge box (Liquidsoap `output.alsa` or an AES67 bridge) into a spare console/router input.
  - Contribution quality: at least 256 kbps MP3/AAC or lossless; never re-encode at low bitrate before the client's processor.
  - On-site edge box option: a small PC at the studio running a Liquidsoap relay with a local buffer and local fallback to the console feed if the internet link drops.
- **Dependencies:** ENG-203, ENG-222.
- **Acceptance Criteria:** Client engineer confirms the program arrives at the switch point at the agreed quality; end-to-end latency measured and documented; link loss handled by the local fallback.

### Task C.5 (ENG-224) – Internet stream outputs

- **Objective:** Keep (or add) internet listening alongside FM.
- **Implementation Details:** Icecast MP3 128 kbps + HE-AAC 64 kbps mounts and HLS (reuses ENG-039, ENG-090). If the client already runs an internet stream fed from their chain, AI programs reach it automatically — no extra output needed; document which path is used.
- **Dependencies:** ENG-222, ENG-039, ENG-090.
- **Acceptance Criteria:** AI program audible on web player and the client's existing internet stream with correct now-playing.

### Task C.6 (ENG-225) – Program source switching (handover at the hour)

- **Objective:** Move air between the client program and the AI-RJ program on schedule, cleanly.
- **Implementation Details:**
  - Mode A internal: Liquidsoap `program` queue starts with the first item at the exact program start; preceding client content runs until then (`switch` with time predicates or orchestrator-controlled `program` gate).
  - Mode A external: if the switch is the client's router/automation, send a trigger (GPIO, API, or automation event) agreed in ENG-203.
  - Handback at program end on the hour boundary; last item in our hour may fade out under the handback.
- **Dependencies:** ENG-222, ENG-223, ENG-232.
- **Acceptance Criteria:** Over 20 scheduled handovers, start and end are within ±2 s of the scheduled time with no silence > 1 s.

### Task C.7 (ENG-226) – Metadata to RDS / now-playing

- **Objective:** Show correct song / program / RJ name on the FM radio display and web player.
- **Implementation Details:** Push now-playing on every item change to the client's RDS encoder or now-playing endpoint (format agreed in ENG-200, e.g. HTTP/UDP/telnet text), plus our API (ENG-058). RJ segments show the program and persona name.
- **Dependencies:** ENG-222, ENG-200.
- **Acceptance Criteria:** RDS and web player update within 5 s of every item change during a full program hour.

### Task C.8 (ENG-227) – Mode C file delivery (only if Mode C is chosen)

- **Objective:** Deliver rendered RJ segments into the client's automation.
- **Implementation Details:** Export each rendered segment as the client's required format, named per their log slot (e.g. `YYYYMMDD_HH_slotNN.wav`) with a sidecar or cart metadata; deliver by watch folder / SFTP / API before T-30 min; confirm receipt; resend on change.
- **Dependencies:** ENG-202, ENG-203, ENG-237.
- **Acceptance Criteria:** A full program hour of segments is imported automatically and plays in the client automation in the correct slots.

---

## D. 1-Hour Program Engine (5-min Song + 5-min RJ)

### Task D.1 (ENG-230) – Program template model

- **Objective:** Describe a 1-hour program as configuration, not code.
- **Implementation Details:**
  ```yaml
  # programs/templates/song_talk_5x5.yaml
  id: song_talk_5x5
  duration_s: 3600
  hard_end: true                     # must hand back on the hour
  pattern:                           # repeated until the hour is full
    - {type: music,   slot: A, target_s: 300, tolerance_s: 60}
    - {type: rj_long, kind: talk_block, target_s: 300, min_s: 180, max_s: 360}
  open:  [{type: jingle, id: program_open}, {type: rj_long, kind: program_open, target_s: 60}]
  close: [{type: rj_long, kind: program_close, target_s: 45}, {type: jingle, id: station_id}]
  talk_block:                        # sub-segments of each 5-min RJ segment
    - {part: back_announce, target_s: 25}
    - {part: main_topic,    target_s: 150, source: topic_pack}
    - {part: listener_corner, target_s: 60, optional: true, condition: has_requests}
    - {part: info,          target_s: 35, source: [time, weather, local_news], optional: true}
    - {part: tease_next,    target_s: 30, talk_over_intro: true}
  bed: {pool: beds_soft, duck_db: -18}
  stingers: {between_parts: sweepers_short}
  ```
  - Ratio is configurable (e.g. 5/5, 4/2, 8/2); `rj_long` is a new segment type.
  - Validation: sum of targets fits the hour within tolerance; unknown part types rejected.
- **Builds on:** `Clock` / `CLOCK_PATTERN` in `<POC>/orchestrator/station.py`; replaces it for program hours. Extends ENG-022.
- **Dependencies:** ENG-022, ENG-204.
- **Acceptance Criteria:** Loader validates templates; the `song_talk_5x5` dry-run plan has 6 songs + 6 talk blocks totalling 3600 s ± 2 s.

### Task D.2 (ENG-231) – Program schedule (grid)

- **Objective:** Decide which program runs when, with which persona and voice.
- **Implementation Details:** `programs` table: `id, name, template_id, persona_id, voice_profile_id, topic_pack_ids, music_rules, schedule (RRULE / weekday + start time), timezone, enabled, version`. Scheduler resolves "what is on at time T" and handles one-off overrides (special day, cancellations).
- **Dependencies:** ENG-230, ENG-020.
- **Acceptance Criteria:** For any timestamp the scheduler returns the right program or "client program"; overrides take precedence over the weekly grid.

### Task D.3 (ENG-232) – Hour Planner (rundown + time budget)

- **Objective:** Produce a timed rundown for the whole hour before writing any script.
- **Implementation Details:**
  - Select the 6 songs first (selector rules from ENG-023/024 + program `music_rules`), using real durations.
  - Compute talk budget: `talk_total = 3600 - open - close - jingles - Σ song_durations`, distribute across talk blocks in proportion to their targets, clamp to `min_s`/`max_s`.
  - If clamping cannot balance the hour, swap a song for a longer/shorter one (max 3 swaps) before changing talk lengths.
  - Output: ordered list of items with `planned_start`, `target_s` and context links (prev/next track).
- **Dependencies:** ENG-230, ENG-231, ENG-023, ENG-024.
- **Acceptance Criteria:** For 100 random hours from the real catalogue, planned total = 3600 s ± 2 s and every talk block is within its min/max.

### Task D.4 (ENG-233) – Context packs for long-form talk

- **Objective:** Give each 5-minute talk block enough grounded material.
- **Implementation Details:** Per talk block, Context Builder adds: prev/next track facts, topic pack item (operator-curated text with source), listener requests/dedications, time/weather, local news headlines (approved feeds), program-specific announcements. Each fact has an ID so `used_facts` can be checked (ENG-053). Topic items are not reused within N days per program.
- **Builds on:** `rj_poc.build_context()`; extends ENG-025.
- **Dependencies:** ENG-025, ENG-252.
- **Acceptance Criteria:** Every talk block context has ≥ 1 main topic item and track facts; no topic repeats within the configured window.

### Task D.5 (ENG-234) – Long-form script writer (multi-part)

- **Objective:** Generate a natural 5-minute RJ segment, not one long monologue.
- **Implementation Details:**
  - Two steps: (1) outline call returns parts with intent and assigned fact IDs; (2) one call per part with a word budget from `target_s × words_per_sec(voice_profile)` (calibrated per voice/language in ENG-242).
  - Structured JSON per part: `{part, text, used_facts, mood, pace, pauses_after_ms}`.
  - Continuity: previous parts of the same block and the last N blocks of the hour are passed in to avoid repetition and keep the thread.
  - Guardrails on each part (ENG-050 – ENG-053); per-part regenerate (max 3) → template fallback for that part only; a block may drop optional parts instead of failing.
  - Uses the stronger LLM tier (ENG-077 / Plan §5.2).
- **Builds on:** `generate_script()`, `check_script()` in `rj_poc.py`; ADK `break_agent.py` / `dj_agent.py`.
- **Dependencies:** ENG-233, ENG-026, ENG-028, ENG-077, ENG-242.
- **Acceptance Criteria:** 50 generated talk blocks pass guardrails; each part's word count is within ±10 % of budget; blind listening review rates ≥ 80 % as "natural" (ENG-286).

### Task D.6 (ENG-235) – Segment assembler (voice + bed + stingers + talk-over)

- **Objective:** Turn the parts into one broadcast-ready audio segment.
- **Implementation Details:**
  - TTS each part with the program voice profile (ENG-241); apply voice FX chain (ENG-034).
  - Mix over a music bed (from the program's bed pool), ducked under voice (`sidechaincompress` as in ENG-035), bed fades in/out at block start/end.
  - Optional short sweepers between parts.
  - Final part (`tease_next`) can be voiced over the next song's intro using the existing link renderer when `intro_ms` allows; otherwise ends cleanly before the song.
  - Output loudness to the house standard (ENG-220).
- **Builds on:** `render_link`, `voice_fx`, ducking mixer in `rj_poc.py`.
- **Dependencies:** ENG-234, ENG-241, ENG-035, ENG-220.
- **Acceptance Criteria:** Assembled segment meets loudness/true-peak targets; voice intelligible over bed (bed ≥ 15 dB under voice); no clicks at joins.

### Task D.7 (ENG-236) – Timing fitter (exact-length segments, hour drift control)

- **Objective:** Each talk block hits its target length so the hour ends on time.
- **Implementation Details:**
  - After assembly, compare actual vs target: within ±3 s → adjust bed tail/pauses; within ±8 % → time-stretch voice (`atempo` 0.94–1.06); beyond → drop/shorten optional part and re-render that part only.
  - Running drift tracker across the hour; last talk block and `program_close` absorb remaining drift; the closing jingle is backtimed to end on the hour.
- **Builds on:** `fit_voice()` in `rj_poc.py`.
- **Dependencies:** ENG-235, ENG-232.
- **Acceptance Criteria:** 100 rendered hours end at 3600 s ± 2 s; no voice stretched beyond ±6 %.

### Task D.8 (ENG-237) – Hour render job and lock

- **Objective:** Render the full hour ahead of air with clear deadlines.
- **Implementation Details:**
  - Worker job per program hour (Arq/Celery from ENG-003): start T-60 min, ready T-30 min, lock and push to `program` queue T-10 min (all configurable).
  - Segments rendered in parallel where independent; state per item: `planned → scripted → voiced → assembled → qa_passed → locked → aired`.
  - If not ready at lock time: fallback item for the missing slot (pre-recorded generic talk block → extra song).
  - Store each item and its report in `segments` (ENG-045) with program/hour IDs.
- **Builds on:** `Station.fill_once` / look-ahead buffer (ENG-041) — program hours use whole-hour rendering instead of item-by-item fill.
- **Dependencies:** ENG-232, ENG-236, ENG-003, ENG-045.
- **Acceptance Criteria:** 7 consecutive days of the pilot program render on time; a forced LLM outage still produces a full hour using fallbacks.

### Task D.9 (ENG-238) – Pre-recorded generic talk blocks (fallback library)

- **Objective:** Always have a usable 3–5 minute talk block if generation fails.
- **Implementation Details:** Per program/persona, keep ≥ 10 evergreen talk blocks (rendered in advance with the same voice profile, no time-specific content), refreshed monthly; used in rotation, never twice in the same day.
- **Dependencies:** ENG-235, ENG-241.
- **Acceptance Criteria:** Fallback library exists for every active program; rotation rule enforced.

### Task D.10 (ENG-239) – Dry-run and preview

- **Objective:** Let operators hear a program before it goes to air.
- **Implementation Details:** "Dry-run hour" renders a full hour to a file (not to air) and shows the timed rundown with scripts; "preview segment" renders one talk block. Available from admin and CLI (`./airj program dry-run <program_id> --date`).
- **Dependencies:** ENG-237.
- **Acceptance Criteria:** Dry-run of the pilot program completes in < 15 min and produces a playable 60-minute file plus rundown.

---

## E. Voice Customisation per Program

### Task E.1 (ENG-240) – Voice profile model

- **Objective:** Make the voice a configurable object that can be assigned per program.
- **Implementation Details:** `voice_profiles` table: `id, name, provider, voice_id, language, locale, rate, pitch, volume, style/emotion (if provider supports), ssml_options, lexicon_id, fx_preset, words_per_sec (calibrated), consent_ref (for custom voices), status`. Program → voice profile (ENG-231). Replaces global `TTS` / `TTS_VOICE` env for program hours (env stays as default).
- **Builds on:** `TTS`, `TTS_VOICE`, `RJ_LANGUAGE` in `.env.example`; `synthesize()` in `rj_poc.py`.
- **Dependencies:** ENG-031, ENG-020.
- **Acceptance Criteria:** Two programs with different voice profiles render in their own voices in the same day.

### Task E.2 (ENG-241) – Multi-provider TTS with profile settings

- **Objective:** Apply all voice profile settings through the TTS abstraction.
- **Implementation Details:** Extend `TTSEngine` (ENG-031) so `synthesize(text, profile)` maps rate/pitch/style to each provider's SSML or API params; per-profile failover voice (same language, similar timbre) so a vendor outage does not change language; cache by `(text, profile_version)`.
- **Dependencies:** ENG-240, ENG-031, ENG-032.
- **Acceptance Criteria:** Changing rate/pitch in a profile is audible in the next preview; failover voice used on simulated provider error.

### Task E.3 (ENG-242) – Voice calibration

- **Objective:** Know how fast each voice speaks so word budgets are accurate.
- **Implementation Details:** Calibration job renders a standard text set per profile and stores `words_per_sec` (and per-language characters/sec for languages where word count is unreliable, e.g. agglutinative scripts). Re-run whenever the profile changes.
- **Dependencies:** ENG-240.
- **Acceptance Criteria:** Predicted vs actual duration error ≤ 5 % on a 20-script test set per profile.

### Task E.4 (ENG-243) – Voice preview and A/B in admin

- **Objective:** Operators pick and tune voices by ear.
- **Implementation Details:** Admin "Voices" screen: list profiles, edit settings, play a sample sentence in the program language, compare two profiles side by side, assign to programs. Changes are versioned (ENG-250).
- **Dependencies:** ENG-240, ENG-251.
- **Acceptance Criteria:** Operator can create a new profile and hear it within 10 s.

### Task E.5 (ENG-244) – Custom / branded voice onboarding

- **Objective:** Support a custom voice (e.g. a station-specific synthetic voice) when the client wants one.
- **Implementation Details:** Provider-specific custom voice process (where offered); voice talent consent, scope (which programs, how long, revocation) stored and linked by `consent_ref`; profile cannot be activated without it. **Cloning the client's existing human RJs requires their written consent** (ENG-112, ENG-296).
- **Dependencies:** ENG-240, ENG-296.
- **Acceptance Criteria:** Activation blocked without consent record; with consent, the custom voice works like any other profile.

### Task E.6 (ENG-245) – Pronunciation lexicon per language/program

- **Objective:** Correct pronunciation of local names, song titles, places and sponsor brands.
- **Implementation Details:** Lexicon entries (`term → phoneme/alias`) per language with program-level overrides; edited in admin; applied in the SSML builder (ENG-032); "test pronunciation" button.
- **Dependencies:** ENG-032, ENG-240.
- **Acceptance Criteria:** Top 100 artist/place names from the client catalogue reviewed and fixed by the client's language reviewer.

---

## F. Content Customisation (CMS)

### Task F.1 (ENG-250) – Versioned content store

- **Objective:** All editable content lives in one versioned store.
- **Implementation Details:** Postgres tables for programs, templates, personas, voice profiles, topic packs, announcements, lexicon, blocklists, prompt fragments. Each change creates a new version with `author, timestamp, diff, status (draft/approved/published)`. Rendering always references the exact versions used (stored in the `segments` report).
- **Dependencies:** ENG-020, ENG-003.
- **Acceptance Criteria:** Any aired segment can be traced to the content versions that produced it; any version can be restored.

### Task F.2 (ENG-251) – Content admin API

- **Objective:** CRUD API for all content types.
- **Implementation Details:** FastAPI endpoints under `/admin/content/*` (programs, templates, personas, voices, topic-packs, announcements, lexicon, blocklists); schema validation; RBAC (ENG-063); audit log for every write.
- **Dependencies:** ENG-250, ENG-058, ENG-063.
- **Acceptance Criteria:** OpenAPI documented; invalid templates rejected with a clear error; every write appears in the audit log.

### Task F.3 (ENG-252) – Topic packs and announcements

- **Objective:** Operators control what the RJ talks about.
- **Implementation Details:** Topic pack = list of items `{title, body, source, language, valid_from/to, programs, tags}`; announcements = mandatory or scheduled reads (station ID, AI disclosure, sponsor reads, events) with frequency rules ("once per hour", "between 07:00–09:00"); sponsor reads clearly marked as sponsored (ENG-102). CSV import for bulk entry.
- **Dependencies:** ENG-250.
- **Acceptance Criteria:** A scheduled announcement is read in every hour it is due; expired items are never used.

### Task F.4 (ENG-253) – Persona editor per program

- **Objective:** Persona (name, tone, catchphrases, do/don't) is editable and assignable per program.
- **Implementation Details:** Persona fields from the Persona Bible (ENG-010) stored as content; the system prompt is built from the persona + guardrail rules (guardrail rules not editable by operators); preview generates a sample block.
- **Builds on:** `PERSONA` / `SYSTEM_TMPL` in `rj_poc.py`; `persona_tool.py` (ADK).
- **Dependencies:** ENG-010, ENG-027, ENG-250.
- **Acceptance Criteria:** Changing the persona's name and tone changes the next preview; guardrail rules remain in the prompt regardless of persona edits.

### Task F.5 (ENG-254) – Script review, edit and override

- **Objective:** Humans can read, edit or replace any script before air.
- **Implementation Details:** Extends Script Review screen (ENG-060/ENG-054): per program hour, show rundown with scripts per part; edit text → re-run guardrails → re-voice that part → re-assemble → timing check; "approve hour"; optional "require approval" flag per program. Manual override text is still moderated.
- **Dependencies:** ENG-054, ENG-060, ENG-237.
- **Acceptance Criteria:** Editing one part re-renders only that part and keeps the hour within timing tolerance; edited scripts are marked "human-edited" in the audit.

### Task F.6 (ENG-255) – Change propagation and hot reload

- **Objective:** Changes take effect without restarts, and predictably.
- **Implementation Details:** Rules: unrendered items use the latest published version; rendered-but-unlocked items show a "content changed – re-render?" flag; locked items unchanged unless forced. Orchestrator subscribes to content change events (Redis pub/sub) instead of re-reading env/files.
- **Dependencies:** ENG-250, ENG-237.
- **Acceptance Criteria:** Publishing a topic change at T-45 min is used in that hour; at T-5 min it is not, unless forced.

### Task F.7 (ENG-256) – Program builder UI

- **Objective:** One screen to set up a program end to end (Flow 2).
- **Implementation Details:** Wizard: schedule → template → persona → voice → music rules → topic packs/announcements → preview → submit for approval. Calendar view of the weekly grid with AI vs client hours.
- **Dependencies:** ENG-231, ENG-243, ENG-251, ENG-239.
- **Acceptance Criteria:** A new operator sets up and previews a program in < 30 min using only the UI.

### Task F.8 (ENG-257) – Approval workflow and roles

- **Objective:** Control who can change what goes to air.
- **Implementation Details:** Roles: viewer, editor, approver, admin (client staff and our staff); content types that need approval (persona, voice, templates, sponsor reads) vs instant (topic items, lexicon); notifications on pending approvals.
- **Dependencies:** ENG-251, ENG-063.
- **Acceptance Criteria:** An editor cannot publish a persona change without approver sign-off.

### Task F.9 (ENG-258) – Client self-service access

- **Objective:** The client's team can manage content themselves.
- **Implementation Details:** Separate client tenant/login, restricted to their station; training session and short user guide (extends `docs/user-guide/USER_GUIDE.md`).
- **Dependencies:** ENG-256, ENG-257.
- **Acceptance Criteria:** Client staff complete a content change unaided during training.

---

## G. RJ Replacement, Rollout and Cutover

### Task G.1 (ENG-260) – Shadow mode

- **Objective:** Run AI programs in parallel without going to air.
- **Implementation Details:** Full chain runs for the pilot hour daily, output recorded only (not connected to the client switch); compare against the client's real hour; client reviews recordings.
- **Dependencies:** ENG-237, ENG-223, ENG-213.
- **Acceptance Criteria:** 7 consecutive shadow days meet the ENG-205 criteria; client sign-off to go on air.

### Task G.2 (ENG-261) – Switch point installation

- **Objective:** Physically/logically connect AI-RJ into the client chain.
- **Implementation Details:** Install edge box / configure router input / configure stream pull per ENG-203; label and document; test with tone and program audio during a quiet period agreed with the client.
- **Dependencies:** ENG-203, ENG-223.
- **Acceptance Criteria:** Client engineer confirms audio and switch control at the switch point; documentation updated.

### Task G.3 (ENG-262) – Pilot on air (one program)

- **Objective:** First AI-hosted hour on the real FM station.
- **Implementation Details:** One program, one slot per day, for 2 weeks; our engineer and the client's engineer on call during the hour for the first week; daily review of logs, recordings and listener feedback.
- **Dependencies:** ENG-260, ENG-261, ENG-225.
- **Acceptance Criteria:** 14 pilot hours with zero dead air beyond the fallback window and hour timing within ±2 s.

### Task G.4 (ENG-263) – Rollback procedure

- **Objective:** Return to the client's original program in one step.
- **Implementation Details:** Documented and tested: (1) admin "Hand back to client" button = gate `program` off → air is client feed; (2) client-side physical bypass at the switch point; both tested monthly.
- **Dependencies:** ENG-222, ENG-261.
- **Acceptance Criteria:** Rollback tested during shadow and pilot; each completes in ≤ 10 s.

### Task G.5 (ENG-264) – Scale-out to all AI program hours

- **Objective:** Move all agreed hours from the existing RJ to AI-RJ.
- **Implementation Details:** Add programs one at a time (≥ 3 days between additions), each passing dry-run and shadow; capacity check for render workers and TTS quotas.
- **Dependencies:** ENG-262.
- **Acceptance Criteria:** All programs in the agreed grid live; render success rate ≥ 99 % over 2 weeks.

### Task G.6 (ENG-265) – Handover and training

- **Objective:** Client can operate day to day.
- **Implementation Details:** Runbooks (program set-up, content change, rollback, incident), training for client operators and engineer, support/escalation process per ENG-205.
- **Dependencies:** ENG-258, ENG-263.
- **Acceptance Criteria:** Client operator performs a rollback and a content change unaided.

---

## H. Monitoring and Operations

### Task H.1 (ENG-270) – Program monitoring dashboard

- **Objective:** See live status of every program hour.
- **Implementation Details:** Grafana / admin live monitor: on-air source (program/client/safe/emergency), current item, hour render state, timing drift, buffer, client feed health, output link health, loudness meters. Extends ENG-059/ENG-065.
- **Dependencies:** ENG-065, ENG-237, ENG-215.
- **Acceptance Criteria:** All the above visible on one screen with < 5 s delay.

### Task H.2 (ENG-271) – Alerting rules

- **Objective:** Notify the right person early.
- **Implementation Details:** Alerts: hour not ready at T-30 (warn) / T-10 (critical); fallback to client feed; silence > 5 s on output; drift > 5 s; output link down; client feed down; TTS/LLM error rate high. Routed to our on-call and the client's engineer.
- **Dependencies:** ENG-270.
- **Acceptance Criteria:** Each alert triggered in a test and received by both parties.

### Task H.3 (ENG-272) – As-run log and reports

- **Objective:** Prove what aired.
- **Implementation Details:** As-run log per hour (planned vs actual start, item, source, duration, content versions); daily report emailed to the client; export CSV for royalty reporting of songs played.
- **Dependencies:** ENG-045, ENG-237.
- **Acceptance Criteria:** As-run log matches the recorder (ENG-213) for a sampled hour.

### Task H.4 (ENG-273) – Cost and quota tracking per program

- **Objective:** Know LLM/TTS cost per program hour.
- **Implementation Details:** Track tokens, TTS characters, render time per hour and program; alert at quota thresholds (extends ENG-105).
- **Dependencies:** ENG-237, ENG-105.
- **Acceptance Criteria:** Cost per program hour visible for the last 30 days.

### Task H.5 (ENG-274) – Secrets and access hygiene

- **Objective:** Protect client credentials and provider keys.
- **Implementation Details:** Client feed/output credentials and provider API keys only in Secret stores (never in `.env.example` or git); key rotation procedure; network allowlist for client endpoints.
- **Dependencies:** ENG-004, ENG-063.
- **Acceptance Criteria:** Secret scan of the repo is clean; rotation tested once.

---

## I. Testing and Validation

### Task I.1 (ENG-280) – Unit tests for program engine

- **Objective:** Cover template validation, scheduler, hour planner, word budgets and timing fitter.
- **Implementation Details:** Pytest with fake catalogue durations, property-based tests for the hour planner (random song lengths always balance or swap), timing fitter edge cases.
- **Dependencies:** ENG-230 – ENG-236.
- **Acceptance Criteria:** ≥ 85 % line coverage on the new modules; CI green.

### Task I.2 (ENG-281) – Playout source-switch tests

- **Objective:** Prove fallback and handover behaviour.
- **Implementation Details:** Docker Compose test with a fake client feed (Icecast playing a tone/loop), Liquidsoap and orchestrator; scenarios: queue empty, feed down, orchestrator killed, program start/end, rollback button.
- **Dependencies:** ENG-212, ENG-222, ENG-225, ENG-263.
- **Acceptance Criteria:** All scenarios meet ENG-212/ENG-225 timings in automated tests.

### Task I.3 (ENG-282) – Long-form content quality suite

- **Objective:** Regression tests for the 5-minute talk blocks.
- **Implementation Details:** 50 fixed contexts per program; checks: guardrails pass, used facts only, no repetition across the hour, word budget, language correctness (native reviewer sample). Extends ENG-131.
- **Dependencies:** ENG-234.
- **Acceptance Criteria:** Suite runs in CI nightly; pass rate ≥ 95 %.

### Task I.4 (ENG-283) – Broadcast audio QA

- **Objective:** Every item meets the house standard.
- **Implementation Details:** Automated `ebur128` loudness, true peak, clipping, silence, bed-to-voice ratio, join clicks, sample rate checks on rendered items; failures block lock (ENG-237). Extends ENG-132.
- **Dependencies:** ENG-220, ENG-235.
- **Acceptance Criteria:** QA runs on every rendered item; a deliberately clipped file is rejected.

### Task I.5 (ENG-284) – Hour timing soak

- **Objective:** Timing holds over many hours.
- **Implementation Details:** Render and play 72 consecutive program hours (off-air) and measure boundary accuracy and drift.
- **Dependencies:** ENG-237, ENG-225.
- **Acceptance Criteria:** All 72 hour boundaries within ±2 s.

### Task I.6 (ENG-285) – End-to-end chain test with client

- **Objective:** Test the full path into the client's chain.
- **Implementation Details:** Joint test window: program output → client switch → processor → (dummy load or off-air test) → off-air receiver capture; verify audio quality, latency, RDS and fallback.
- **Dependencies:** ENG-261.
- **Acceptance Criteria:** Client engineer signs the test report.

### Task I.7 (ENG-286) – Listener / client listening panel

- **Objective:** Human judgement of naturalness and fit to the station.
- **Implementation Details:** Weekly panel during shadow and pilot (client staff + target listeners); score naturalness, persona fit, pronunciation, repetitiveness; feed issues back into persona/lexicon/templates. Extends ENG-137.
- **Dependencies:** ENG-260.
- **Acceptance Criteria:** Average naturalness ≥ 4/5 before scale-out (ENG-264).

### Task I.8 (ENG-287) – Content change tests

- **Objective:** Verify Flow 5 rules.
- **Implementation Details:** Automated tests for propagation rules (ENG-255), approval enforcement (ENG-257), and override re-render (ENG-254).
- **Dependencies:** ENG-254, ENG-255, ENG-257.
- **Acceptance Criteria:** All rules covered by tests and passing.

---

## J. Deployment

### Task J.1 (ENG-290) – Deployment topology for the client

- **Objective:** Decide where each component runs.
- **Implementation Details:** Cloud: orchestrator, workers, Postgres/Redis, admin, render storage. Studio edge (if Mode A with AoIP/sound card, or for local resilience): Liquidsoap relay with local buffer and local fallback. Network: VPN or SRT with encryption between cloud and studio.
- **Dependencies:** ENG-203, ENG-142.
- **Acceptance Criteria:** Topology documented; studio edge survives a 5-minute internet outage without dead air (local fallback).

### Task J.2 (ENG-291) – Environment configuration

- **Objective:** Per-client configuration without code changes.
- **Implementation Details:** New config keys: `CLIENT_FEED_URL`, `CLIENT_FEED_MODE`, `PROGRAM_OUTPUT_MODE`, `PROGRAM_OUTPUT_URL`, `HOUSE_LUFS`, `HOUR_RENDER_START_MIN`, `HOUR_LOCK_MIN`, `RDS_ENDPOINT`; added to `.env.example` (placeholders only), `k8s/01-configmap.yaml` and `02-secret.example.yaml`.
- **Builds on:** `<POC>/.env.example`, `<POC>/k8s/`.
- **Dependencies:** ENG-004, ENG-274.
- **Acceptance Criteria:** A second client could be configured using only config and admin content.

### Task J.3 (ENG-292) – Staging environment with a simulated client

- **Objective:** Test every release before it reaches the client's air.
- **Implementation Details:** Staging stack with a simulated client feed and a simulated client switch/receiver; release checklist includes ENG-281 and a dry-run hour.
- **Dependencies:** ENG-281, ENG-239.
- **Acceptance Criteria:** No release goes to production without a green staging run.

---

## K. Legal and Compliance

### Task K.1 (ENG-295) – Music rights for AI programs and internet streaming

- **Objective:** Confirm the client's licences cover use of their catalogue by our system and any internet streams.
- **Implementation Details:** Review client's FM and streaming licences (e.g. IPRS/PPL in India — confirm with counsel); data-processing / service agreement for holding their catalogue; per-track `licence_ok` enforced by the selector.
- **Dependencies:** ENG-110, ENG-221.
- **Acceptance Criteria:** Written confirmation from the client/counsel before ENG-262.

### Task K.2 (ENG-296) – Voice and persona rights

- **Objective:** No voice or persona is used without rights.
- **Implementation Details:** Stock vendor voice terms checked for broadcast use; consent records for any custom/cloned voice (ENG-112, ENG-244); persona must not impersonate an existing RJ without consent.
- **Dependencies:** ENG-112.
- **Acceptance Criteria:** Rights record exists for every active voice profile.

### Task K.3 (ENG-297) – Broadcast compliance and AI disclosure

- **Objective:** Meet broadcaster obligations for AI-hosted content.
- **Implementation Details:** Confirm local broadcast content code and logging/retention requirements with the client; AI disclosure line in each program (announcement in ENG-252) and on the station page (ENG-111); escalation path for complaints (ENG-075).
- **Dependencies:** ENG-111, ENG-252.
- **Acceptance Criteria:** Compliance checklist signed by the client before ENG-262.

---

## L. Final End-to-End Acceptance

### Task L.1 (ENG-299) – Client acceptance

- **Objective:** Confirm all six client requirements are met in production.
- **Implementation Details:** Run the ENG-205 acceptance sheet over 2 weeks of production; demonstrate each requirement:
  - R1 songs stream from the synced catalogue to FM and internet outputs;
  - R2 a 1-hour program with 5-min songs and 5-min RJ blocks ends on the hour;
  - R3 two programs with different voices on the same day;
  - R4 the client's FM chain downstream of the switch point is unchanged, and rollback works;
  - R5 an operator changes topic, announcement, persona and voice and sees it on air in the next eligible hour;
  - R6 the client feed is ingested, monitored, recorded and used as fallback.
- **Dependencies:** ENG-264, ENG-265, ENG-284, ENG-285, ENG-295, ENG-296, ENG-297.
- **Acceptance Criteria:** Client sign-off.

---

## Suggested Delivery Order

| Sprint (2 weeks) | Focus | Key tasks | Exit |
|---|---|---|---|
| S1 | Discovery + foundations | ENG-200 – ENG-205, ENG-220, ENG-230 | Mode ADR approved; pilot program brief signed |
| S2 | Ingest + playout graph | ENG-210 – ENG-213, ENG-221, ENG-222, ENG-240 – ENG-242 | Client feed ingested and used as fallback in staging |
| S3 | 1-hour engine | ENG-231 – ENG-237, ENG-280 | Dry-run hour of the pilot program ends on time |
| S4 | Customisation | ENG-243, ENG-245, ENG-250 – ENG-255, ENG-239 | Operators can change content and voice; previews work |
| S5 | Integration + shadow | ENG-223, ENG-225, ENG-226, ENG-261, ENG-270, ENG-271, ENG-281 – ENG-285, ENG-260 | 7 shadow days meet SLA |
| S6 | Pilot on air | ENG-262, ENG-263, ENG-272, ENG-286, ENG-295 – ENG-297 | 14 pilot hours on air |
| S7+ | Scale-out + handover | ENG-256 – ENG-258, ENG-264, ENG-265, ENG-299 | Client acceptance |

Mode-specific tasks: ENG-216 only for Mode B, ENG-227 only for Mode C.

### Prerequisites from `engineering_task.md`

Program hours depend on these earlier tasks being at least production-ready: ENG-003 (Postgres/Redis/workers), ENG-020/021 (data model, analysis), ENG-031/032/034 (TTS, SSML, FX), ENG-035 (ducking), ENG-045 (segment log), ENG-050 – ENG-054 (guardrails, human review), ENG-058 – ENG-063 (API, admin, auth), ENG-065 (monitoring), ENG-077 (long-form segment).

---

## Appendix A – Open Questions for the Client

1. Which playout/automation software do you use (name/version)? Can it import external audio files or send cue/GPIO events?
2. Where in your chain can an external program source be switched in (console input, router, automation input, stream pull)?
3. What format and protocol can you give us for your program feed (Icecast/SHOUTcast URL, HLS, SRT, analog/AES)?
4. Which hours/programs should be AI-hosted first? Which languages?
5. Is the 5-min song / 5-min talk ratio fixed, or should it vary per program?
6. Do you want talk over song intros, or clean talk blocks only?
7. Who approves content (scripts, personas, voices) on your side, and should every hour need approval at first?
8. Should the AI voice resemble a specific person? (Requires written consent.)
9. Do you run RDS / now-playing, and how is it fed?
10. What are your loudness/processing targets and logging/retention obligations?
11. Do your music licences cover internet streaming and use of the catalogue by a third-party system?
12. Ads/sponsor reads: will the AI read them, or will your automation keep playing produced ads?

## Appendix B – Requirement Traceability

| Requirement | Tasks |
|---|---|
| R1 Song streaming | ENG-220 – ENG-226, ENG-221, ENG-295 |
| R2 5-min RJ per 5-min song, 1-hour program | ENG-204, ENG-230 – ENG-239, ENG-280, ENG-282, ENG-284 |
| R3 Voice per program | ENG-240 – ENG-245, ENG-296 |
| R4 Replace RJ, keep FM flow | ENG-200, ENG-203, ENG-223, ENG-225, ENG-226, ENG-260 – ENG-265, ENG-285 |
| R5 Customisable content | ENG-250 – ENG-258, ENG-287 |
| R6 Client FM audio ingest | ENG-201, ENG-210 – ENG-216, ENG-281 |
