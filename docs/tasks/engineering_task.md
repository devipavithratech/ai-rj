# Engineering Task

**Project:** AI Radio Jockey (AI-RJ)
**Source of truth:** `docs/plan/AI_Radio_Jockey_Implementation_Plan.md` (Version 1.0, 24 Sep 2026)
**Companion tracker:** `docs/task/progress.md` (same Task IDs)
**Audience:** Tech lead / architect / dev team

---

## How to Use This Document

- Every task has a unique **Task ID** (`ENG-xxx`). The same ID is used in `progress.md`.
- Tasks are grouped by the roadmap phases of the Implementation Plan (Section 15): **Phase 0 Discovery**, **Phase 1 MVP station**, **Phase 2 Quality + safety**, **Phase 3 Interaction**, **Phase 4 Live/real-time**, **Phase 5 Scale + growth**, plus cross-cutting sections for legal/compliance, integration, testing, deployment and final validation.
- Each task lists: **Objective**, **Implementation Details**, **Dependencies** (other Task IDs) and **Acceptance Criteria**.
- "Plan §x.y" references point to the section of the Implementation Plan the task is derived from.
- Repository paths follow the Suggested Repository Layout (Plan §17).

---

## Project Overview

### What we are building (Plan §1)

An **AI Radio Jockey** is a software-driven radio host that runs a 24×7 internet radio station: it picks and sequences music, talks between songs in a consistent persona (intros, back-announcements, weather, news, trivia, dedications), reacts to time of day and listener input, and streams everything as a continuous, broadcast-quality audio stream.

It is three products in one:

| Layer | Analogy | What it does |
|---|---|---|
| Programming brain | Station programmer + RJ writer | Decides *what plays next* and *what the RJ says* |
| Voice | The RJ's mouth | Turns script into expressive speech (TTS), optionally listens to callers (ASR) |
| Broadcast engine | Studio console + transmitter | Mixes voice over music, ducks levels, crossfades, never lets dead air happen, streams to listeners |

### Goals (Plan §1.1)

- 24×7 unattended operation with **zero dead air** (fallback at every layer).
- A believable, consistent **RJ persona** (name, language, humour, catchphrases, mood by daypart).
- **Grounded** talk: facts (song, artist, news, weather) come from data sources, never hallucinated.
- Optional **listener interaction**: song requests, dedications, voice notes, live call-in.
- Web + mobile player with now-playing metadata, plus an admin console for control.

### Non-Goals for v1 (Plan §1.2) — no tasks are created for these

- Real-time cloning of a real, named RJ's voice without written consent.
- Music generation (v1 plays **licensed** catalog music).
- Terrestrial FM transmission (internet streaming only).

### Key design principle — Pre-render, Don't Real-time (Plan §1.3)

Radio is a **queue problem, not a chat problem.** The orchestrator stays **10–15 minutes ahead of air**: it plans the schedule, writes scripts, synthesises audio, mixes voice-over-intro, and pushes finished files into the playout queue. This gives tolerance to LLM/TTS latency spikes and outages, simple reliable playout (Liquidsoap just plays files) and a chance to run QA/moderation on every script before it airs. Only **live interaction** (call-in, real-time chat) needs the low-latency streaming pipeline (Phase 4).

### High-level architecture (Plan §2)

```
Data Sources (News RSS/APIs, Weather API, Trivia/facts, Listener input)
        |
        v
CONTENT SERVICES: Music catalog (DB+files), Metadata (MusicBrainz),
                  News/Weather/Trivia, Listener requests
        |
        v
ORCHESTRATOR (Python / FastAPI)
  Scheduler (clock) -> Rundown Builder -> Script Writer (LLM)
  -> Guardrails/Moderation -> TTS -> Mixer (ffmpeg)
  (Redis queue / Postgres state)
        | push finished segments
        v
PLAYOUT ENGINE: Liquidsoap (request.queue)
  queue -> crossfade -> loudness normalise -> fallback
  (safe playlist / emergency jingle if queue empty)
        |
        +--> Icecast (MP3/AAC) --+
        +--> HLS packager -------+--> CDN / Nginx
                                        |
                 Web player (React) / Mobile app (Flutter/Android) / 3rd-party (TuneIn)

Live interaction path (optional, Phase 3/4):
Listener voice/WebRTC/SIP -> ASR (streaming) -> LLM -> TTS (streaming)
-> injected into playout via a harbor input / live source
```

### Components and recommended technology (Plan §2.1)

| Concern | Recommended (default) | Alternatives |
|---|---|---|
| Orchestrator | Python 3.12 + FastAPI + asyncio, Celery/Arq workers | Node.js/NestJS, Go |
| State / queue | PostgreSQL 16 + Redis 7 | RabbitMQ, NATS |
| LLM (script writer) | Hosted frontier LLM API with structured JSON output | Self-hosted Llama / Qwen / Gemma class model via vLLM |
| TTS (voice) | Managed neural TTS | Self-hosted open-source TTS on GPU |
| ASR (listener voice) | Whisper-family (faster-whisper) or a managed streaming ASR | Deepgram, Google STT, Azure STT |
| Playout engine | Liquidsoap 2.x | AzuraCast (turnkey), ffmpeg loops |
| Streaming server | Icecast 2.4 + HLS output | Shoutcast, nginx-rtmp |
| Audio processing | ffmpeg, `pyloudnorm`, `librosa` | SoX |
| Frontend | React + Vite (web), Flutter or Kotlin (mobile) | Next.js |
| Realtime (live path) | LiveKit or Pipecat for WebRTC voice agents | Twilio/Exotel SIP for phone call-in |
| Observability | Prometheus + Grafana + Loki, Sentry | Datadog |
| Deployment | Docker Compose (MVP) -> Kubernetes | Nomad |

> Plan tip: for a fast MVP, AzuraCast (Icecast + Liquidsoap + web admin + API) can be run with the orchestrator only uploading/queueing segments through its API; migrate to hand-written Liquidsoap when finer control is needed.

### Roadmap and team (Plan §15)

| Phase | Duration | Exit criteria |
|---|---|---|
| 0. Discovery | 1 week | Chosen engines; 10-min demo clip approved |
| 1. MVP station | 3–4 weeks | 24-hour unattended run, zero dead air |
| 2. Quality + safety | 3 weeks | 72-hour soak test; moderation red-team passed |
| 3. Interaction | 3–4 weeks | Dedications on-air daily; <1% rejected-after-air |
| 4. Live/real-time | 4–6 weeks | End-to-end latency < 2 s; moderator tools in place |
| 5. Scale + growth | Ongoing | 5k concurrent listeners load-tested |

**Team (MVP):** 1 backend/ML-ops engineer (Python), 1 audio/streaming engineer (Liquidsoap/ffmpeg) — can be the same person early, 1 frontend engineer, 0.5 designer, 0.5 content/persona writer, part-time legal advisor. Realistic MVP in ~6–8 weeks with 2–3 engineers.

### Task index

| Section | Task IDs |
|---|---|
| Prerequisites / Environment Setup | ENG-001 – ENG-004 |
| Phase 0 – Discovery | ENG-010 – ENG-016 |
| Phase 1 – MVP Station | ENG-020 – ENG-049 |
| Phase 2 – Quality + Safety | ENG-050 – ENG-068 |
| Phase 3 – Interaction | ENG-070 – ENG-076 |
| Phase 4 – Live / Real-time | ENG-077, ENG-080 – ENG-089 |
| Phase 5 – Scale + Growth | ENG-090 – ENG-106 |
| Legal, Licensing and Ethics | ENG-110 – ENG-114 |
| Integration Tasks | ENG-120 – ENG-124 |
| Testing & Validation | ENG-130 – ENG-138 |
| Deployment / Release | ENG-140 – ENG-143 |
| Final End-to-End Validation | ENG-150 – ENG-151 |

---

## Prerequisites / Environment Setup

### Task P.1 (ENG-001) – Repository layout scaffold

- **Objective:** Create the repository structure defined in Plan §17 so every module has a home.
- **Implementation Details:**
  - Create the layout:
    ```
    ai-rj/
    ├── docker-compose.yml
    ├── liquidsoap/station.liq
    ├── orchestrator/
    │   ├── main.py          # programming loop
    │   ├── clock/           # YAML clocks + loader
    │   ├── selector/        # music selection rules + scoring
    │   ├── context/         # weather, news, trivia, requests builders
    │   ├── llm/             # provider adapters, prompts, schemas
    │   ├── guardrails/      # moderation, fact-check, blocklists
    │   ├── tts/             # engine adapters (base.py, azure.py, ...)
    │   ├── audio/           # fx chain, ducking mixer, loudness
    │   ├── playout/         # liquidsoap client, buffer tracking
    │   └── models/          # SQLAlchemy models, migrations (Alembic)
    ├── api/                 # FastAPI: now-playing, requests, admin
    ├── web/                 # React listener player + admin console
    ├── mobile/              # Flutter/Kotlin app
    ├── realtime/            # LiveKit/Pipecat voice agent (Phase 4)
    ├── ops/                 # Prometheus rules, Grafana dashboards, probes
    └── docs/                # persona bible, runbooks, licences
    ```
  - Add placeholder `README` per top-level folder describing its responsibility.
- **Dependencies:** None.
- **Acceptance Criteria:** All folders exist; each module referenced in later tasks maps to one folder; the orchestrator sub-packages match the list above.

### Task P.2 (ENG-002) – Base toolchain and container images

- **Objective:** Provide a reproducible environment for the orchestrator, playout and streaming services.
- **Implementation Details:**
  - Orchestrator image on **Python 3.12** with **ffmpeg** installed (audio processing), plus Python libraries for `pyloudnorm` and `librosa` (Plan §2.1).
  - Playout image: **Liquidsoap 2.x** (the Plan's script was run against **Liquidsoap 2.2.4**; older 2.x syntax `settings.x := ...` / `getenv(...)` does not work on 2.2). Note: the Plan's abridged compose uses `savonet/liquidsoap:v2.3.0` — pin and test the version actually used.
  - Streaming image: **Icecast 2.4** (script verified with Icecast 2.4.4).
  - Docker + Docker Compose available on developer machines.
- **Dependencies:** ENG-001.
- **Acceptance Criteria:** `docker compose build` succeeds for orchestrator, Liquidsoap and Icecast; `ffmpeg -version` works inside the orchestrator container; Liquidsoap version matches the tested version.

### Task P.3 (ENG-003) – State and queue infrastructure (PostgreSQL 16 + Redis 7)

- **Objective:** Stand up the state store and work queue recommended in Plan §2.1 / §11.1.
- **Implementation Details:**
  - Add `postgres:16` (volume `pgdata:/var/lib/postgresql/data`) and `redis:7` services to Docker Compose.
  - Configure orchestrator workers with **Celery or Arq** on Redis for asynchronous rendering jobs.
  - SQLAlchemy models + **Alembic** migrations under `orchestrator/models/` (Plan §17).
- **Dependencies:** ENG-001, ENG-002.
- **Acceptance Criteria:** Postgres and Redis containers start healthy; orchestrator connects to both; `alembic upgrade head` runs cleanly against an empty database.

### Task P.4 (ENG-004) – Configuration and environment variables

- **Objective:** Keep all deploy-specific values out of code (Plan §11.1 `env_file: .env`).
- **Implementation Details:**
  - Provide a `.env.example` covering Icecast passwords, Liquidsoap host/port, LLM provider key/model, TTS engine/voice, language, look-ahead buffer target, clock selection, weather location.
  - Liquidsoap reads `ICECAST_HOST`, `ICECAST_PORT`, `ICECAST_SOURCE_PASSWORD`, `SAFE_DIR` via `environment.get(...)` (Plan §7.2).
  - Note: in production secrets move to a vault (see ENG-099).
- **Dependencies:** ENG-001.
- **Acceptance Criteria:** A new developer can copy `.env.example` to `.env`, fill keys and start the stack without editing code.

---

## Phase 0 – Discovery (1 week)

### Task 0.1 (ENG-010) – Persona Bible

- **Objective:** Define the RJ as a product (Plan §3, §3.1); the Persona Bible becomes the LLM system prompt.
- **Implementation Details:**
  - Write a 1–2 page Persona Bible in `docs/` with every field from the template:

    | Field | Example |
    |---|---|
    | Name / on-air handle | "RJ Nila" |
    | Language(s) | Tamil + English mix ("Tanglish"), or Hindi/English, or pure English |
    | Voice character | Warm, upbeat, slightly cheeky; 25–30 years old |
    | Daypart moods | Morning: energetic; Afternoon: light; Evening drive: peppy; Night: mellow |
    | Catchphrases | 3–5 sign-off/intro lines (rotate, don't repeat within 2 hours) |
    | Taboos | Politics endorsement, religion debate, medical/financial advice, naming real private persons, profanity |
    | Knowledge boundaries | Only talks about facts supplied in context; says "I'm not sure" otherwise |
    | Disclosure | Identifies as an AI host on the station page and periodically on-air |
  - Include the sample persona prompt snippet (Plan Appendix B) adapted to the chosen language: *"You are RJ Nila, a cheerful, witty AI radio host ... Never claim to be human. If asked about something not in CONTEXT, say you'll check and move on."*
- **Dependencies:** ENG-011.
- **Acceptance Criteria:** Persona Bible document approved; all eight fields filled; catchphrase list has 3–5 entries; it can be pasted verbatim into the system prompt (ENG-027).

### Task 0.2 (ENG-011) – Language, station name and target audience decision

- **Objective:** Decide language(s), station name and target audience (Plan §18 step 1).
- **Implementation Details:** Record the decision (e.g., Tanglish / Hindi-English / English) and station name in `docs/`; this drives TTS voice choice, pronunciation lexicon (ENG-032), language quota (ENG-023) and LLM multilingual testing (ENG-014).
- **Dependencies:** None.
- **Acceptance Criteria:** Written decision record exists and is referenced by ENG-010, ENG-013, ENG-014.

### Task 0.3 (ENG-012) – Music source and licensing route

- **Objective:** Decide the music source (licensed catalog vs royalty-free) and start the licensing conversation (Plan §18 step 2, §12, §16).
- **Implementation Details:** See ENG-110 for licensing obligations. Outcome feeds the `tracks.license_ref` field (ENG-020).
- **Dependencies:** None.
- **Acceptance Criteria:** Chosen music source documented; licensing conversation started (or royalty-free catalog chosen as fallback).

### Task 0.4 (ENG-013) – TTS bake-off

- **Objective:** Choose primary + fallback TTS engines (Plan §6.1, §18 step 3).
- **Implementation Details:**
  - Candidates from the options table: managed neural TTS (Azure, Google, Amazon Polly, ElevenLabs, etc.), Indic-specialised providers/models (e.g., Sarvam, AI4Bharat Indic Parler-TTS), open-source self-hosted (Kokoro, XTTS-class, Piper, F5/Orpheus-class). Voice cloning only with a signed consent contract.
  - Run **the same 20 scripts × 3–4 engines**, blind-rated by **10+ listeners** on naturalness, warmth, pronunciation of names/loan-words, and stamina (does it sound robotic after 5 minutes?).
  - Verify commercial-use licences and current pricing before deciding.
- **Dependencies:** ENG-011.
- **Acceptance Criteria:** Ratings recorded; primary and secondary engines selected with licence verification notes.

### Task 0.5 (ENG-014) – LLM selection and multilingual evaluation

- **Objective:** Choose the script-writer LLM (Plan §5.2).
- **Implementation Details:**
  - Optimise for **quality and instruction-following**, not speed (1–5 s off-air is fine).
  - Require JSON-schema / tool-calling mode for guaranteed parseable output.
  - Test code-mixed scripts (e.g., Tamil-English) with a blind listening test.
  - Cost model: ~150–300 output tokens per segment, ~40–60 segments/hour; mid-tier model for most segments, stronger model for news/long-form.
  - Self-host (vLLM on a single 24–48 GB GPU, 7–14B class) only if data residency or per-token cost requires it (ENG-104).
- **Dependencies:** ENG-011.
- **Acceptance Criteria:** Model(s) chosen per segment tier; structured-output mode confirmed; blind test results recorded.

### Task 0.6 (ENG-015) – Success metrics definition

- **Objective:** Define measurable success metrics (Plan §18 step 6).
- **Implementation Details:** Dead-air minutes/week (target 0), average listening time, listener-rated naturalness (≥ 4/5), moderation-fail-after-air (0).
- **Dependencies:** None.
- **Acceptance Criteria:** Metrics documented with targets and measurement source; used by ENG-150.

### Task 0.7 (ENG-016) – Phase 0 exit: 10-minute demo clip

- **Objective:** Meet the Phase 0 exit criteria (Plan §15).
- **Implementation Details:** Produce a 10-minute demo clip using the chosen engines (output of ENG-048 thin slice extended to 10 minutes).
- **Dependencies:** ENG-013, ENG-014, ENG-048.
- **Acceptance Criteria:** Engines chosen; 10-minute demo clip approved by stakeholders.

---

## Phase 1 – MVP Station (3–4 weeks)

Deliverables (Plan §15): library ingest + analysis, selector, clock, LLM link generation, TTS, ffmpeg mixer, Liquidsoap + Icecast, minimal web player, safe-mode fallback.

### 1A. Data Model

#### Task 1.1 (ENG-020) – PostgreSQL schema and models

- **Objective:** Implement the data model in Plan §4.
- **Implementation Details:**
  - Create via Alembic migration (ENG-003):
    ```sql
    CREATE TABLE tracks (
      id BIGSERIAL PRIMARY KEY, title TEXT NOT NULL, artist TEXT NOT NULL, album TEXT,
      language TEXT,            -- 'ta','hi','en'
      genre TEXT[], bpm REAL,
      energy REAL,              -- 0..1 (computed by analysis)
      valence REAL,             -- 0..1 mood
      explicit BOOLEAN DEFAULT FALSE, duration_ms INT NOT NULL,
      intro_ms INT,             -- vocal start point (for talk-over)
      outro_ms INT,             -- where fade/vocal ends
      file_path TEXT NOT NULL,
      lufs REAL,                -- integrated loudness
      mbid UUID,                -- MusicBrainz id
      license_ref TEXT NOT NULL,
      facts JSONB,              -- curated trivia [{fact, source_url}]
      active BOOLEAN DEFAULT TRUE);
    CREATE TABLE play_log (id BIGSERIAL PRIMARY KEY, aired_at TIMESTAMPTZ NOT NULL,
      kind TEXT NOT NULL,       -- music|rj|jingle|ad
      track_id BIGINT REFERENCES tracks(id), segment_id BIGINT, duration_ms INT);
    CREATE TABLE segments (id BIGSERIAL PRIMARY KEY, kind TEXT NOT NULL,
      script_text TEXT NOT NULL, ssml TEXT,
      context_json JSONB NOT NULL,  -- exact data given to the LLM (audit)
      audio_path TEXT,
      status TEXT NOT NULL,         -- draft|approved|rejected|rendered|aired
      moderation JSONB, llm_model TEXT, tts_voice TEXT,
      created_at TIMESTAMPTZ DEFAULT now());
    CREATE TABLE listener_requests (id BIGSERIAL PRIMARY KEY,
      channel TEXT,                 -- web|whatsapp|voice
      display_name TEXT, message TEXT, audio_path TEXT,
      track_id BIGINT REFERENCES tracks(id),
      status TEXT DEFAULT 'pending', -- pending|approved|rejected|aired
      moderation JSONB, created_at TIMESTAMPTZ DEFAULT now());
    CREATE INDEX ON play_log (aired_at DESC);
    CREATE INDEX ON tracks USING GIN (genre);
    ```
  - SQLAlchemy models for all four tables in `orchestrator/models/`.
- **Dependencies:** ENG-003.
- **Acceptance Criteria:** Migration creates all tables and both indexes; ORM round-trip tests pass for each table; status enums match the comments above.

### 1B. Music Library

#### Task 1.2 (ENG-021) – Track ingest and analysis pipeline

- **Objective:** Populate `tracks` with analysed metadata on ingest (Plan §4 "Track analysis pipeline").
- **Implementation Details:**
  1. ffmpeg `loudnorm` measurement -> `tracks.lufs`.
  2. `librosa` for BPM / energy (and valence) -> `bpm`, `energy`, `valence`.
  3. Intro/outro detection (energy + silence + optional vocal-activity detection with a source-separation or VAD model) -> `intro_ms`, `outro_ms`.
  4. MusicBrainz lookup for metadata -> `mbid`, album, etc.
  5. Curated `facts` (`[{fact, source_url}]`) entered/edited by an operator (Library screen, ENG-061).
  - Store `license_ref` (mandatory) and `explicit`, `language`, `genre`.
- **Dependencies:** ENG-020, ENG-012.
- **Acceptance Criteria:** Ingesting an audio file creates a `tracks` row with lufs, bpm, energy, intro_ms, outro_ms filled; tracks without a licence reference are rejected; analysis status visible.

### 1C. Programming Clock

#### Task 1.3 (ENG-022) – Format clock (YAML) loader and daypart mapping

- **Objective:** Encode the station clock hour as config, not code (Plan §3.2).
- **Implementation Details:**
  - YAML clock files in `orchestrator/clock/`, e.g. `clock_morning.yaml`:
    ```yaml
    hour:
      - {type: jingle,  id: station_id}            # 0:00  ~5s
      - {type: music,   slot: A}                   # 0:05  ~4m
      - {type: rj_link, kind: intro_next}          # talk-over the intro of next song
      - {type: music,   slot: A}
      - {type: music,   slot: B}
      - {type: rj_break, kind: weather_time}       # ~30s
      - {type: music,   slot: B}
      - {type: ad_or_promo, pool: house_promos}    # ~20s
      - {type: music,   slot: C}
      - {type: rj_break, kind: news_brief}         # ~60s, only at :00 and :30
      - {type: music,   slot: A}
      - {type: rj_break, kind: dedication}         # only if requests exist
      - {type: music,   slot: B}
    ```
  - Slot categories `A/B/C` (e.g., A = current hits, B = recent favourites, C = old classics).
  - Daypart mapping (morning / afternoon / evening drive / night) selects which clock is active.
  - Conditional entries: `news_brief` only at :00 and :30; `dedication` only if approved requests exist.
  - `clock.next_slot()` returns the next slot "from YAML clock + time of day" (Plan §8.2).
- **Dependencies:** ENG-001.
- **Acceptance Criteria:** Loader validates clock files and rejects unknown types; `next_slot()` cycles the hour template; daypart switch selects the correct clock; conditional slots are skipped when their condition is false.

### 1D. Music Selection

#### Task 1.4 (ENG-023) – Selector hard constraints

- **Objective:** Enforce music rotation rules (Plan §3.2, §8.3).
- **Implementation Details:** `selector.pick(slot, constraints=recent_plays())` enforces:
  - artist separation **≥ 60 min**; song separation **≥ 4 h**;
  - language quota per hour; explicit-content flag by daypart; licence active (`tracks.active`, licence valid);
  - track must belong to the requested slot category (A/B/C);
  - `peek_next_track()` for link segments that need to know the next song (Plan §8.2).
  - Recent plays come from `play_log`.
- **Dependencies:** ENG-020, ENG-022.
- **Acceptance Criteria:** Property-based tests (ENG-130) prove no artist repeats within 60 min and no song within 4 h across long simulated schedules; explicit tracks never selected in restricted dayparts; inactive/unlicensed tracks never selected.

#### Task 1.5 (ENG-024) – Selector soft scoring and energy curve

- **Objective:** Pick the best eligible track (Plan §8.3).
- **Implementation Details:**
  - `score = w1*energy_fit + w2*tempo_flow + w3*freshness + w4*popularity + w5*mood_fit + rand()`; pick top-K weighted-random.
  - Energy curve per daypart (morning ramps up, night ramps down).
  - Penalise BPM jumps > 25 between adjacent songs.
  - Weights configurable.
- **Dependencies:** ENG-023, ENG-021 (bpm/energy/valence).
- **Acceptance Criteria:** Unit tests show BPM jumps > 25 are penalised, the energy curve follows the daypart, and selection is weighted-random among top-K.

### 1E. Context and Script Generation (the Brain)

#### Task 1.6 (ENG-025) – Context Builder

- **Objective:** Assemble only verified facts for the LLM (Plan §5.1).
- **Implementation Details:**
  - Module `orchestrator/context/` produces:
    ```json
    {
      "daypart": "morning",
      "local_time": "07:42",
      "weather": {"temp_c": 29, "summary": "partly cloudy", "rain_chance": 20},
      "prev_track": {"title": "...", "artist": "..."},
      "next_track": {"title": "...", "artist": "...", "facts": ["Released in 2003", "..."]},
      "recent_rj_lines": ["<last 5 things RJ said, to avoid repetition>"],
      "listener_dedication": {"name": "Priya", "message": "Happy birthday Anna!"},
      "max_words": 45
    }
    ```
  - Data sources: weather (ENG-055), news (ENG-056), trivia (ENG-057), requests (ENG-071).
  - Persist the exact context in `segments.context_json` (ENG-045).
- **Dependencies:** ENG-020, ENG-023.
- **Acceptance Criteria:** Context contains every field above when the data exists; fields are omitted (never invented) when a source is unavailable; listener text inside the context is sanitised (ENG-050).

#### Task 1.7 (ENG-026) – LLM provider adapters with structured JSON output

- **Objective:** Pluggable script-writer LLM with guaranteed parseable output (Plan §2.1, §5.1, §5.2).
- **Implementation Details:**
  - `orchestrator/llm/` adapter interface `llm.generate(persona, ctx, max_words)`; hosted frontier LLM adapter as default; self-hosted vLLM adapter as alternative (ENG-104).
  - Use JSON-schema / tool-calling mode. Output schema:
    `{"text": str, "emotion": "excited|warm|calm|playful", "pace": "slow|normal|fast", "pauses_after_ms": [int], "used_facts": [str]}`
  - Validate against the schema; schema failures count as a failed attempt (ENG-028).
  - Record `llm_model` on the segment.
- **Dependencies:** ENG-014.
- **Acceptance Criteria:** Adapter returns validated objects with all five fields; invalid JSON raises a schema error handled by the retry loop; provider is selectable via config.

#### Task 1.8 (ENG-027) – Persona system prompt

- **Objective:** Implement the system prompt skeleton (Plan §5.1).
- **Implementation Details:**
  ```text
  You are RJ Nila, an AI radio host for "<Station Name>".
  PERSONA: <paste persona bible>
  RULES:
  1. Use ONLY facts in CONTEXT. If a fact is not in CONTEXT, do not state it.
  2. Never invent quotes, chart positions, release years, or news.
  3. Keep to max_words. Spoken style: short sentences, contractions, no lists.
  4. Do not repeat phrases from recent_rj_lines.
  5. No politics endorsements, medical/financial advice, or profanity.
  6. Output valid JSON matching the schema. No markdown.
  SCHEMA: {"text": str, "emotion": "excited|warm|calm|playful", "pace": "slow|normal|fast",
           "pauses_after_ms": [int], "used_facts": [str]}
  ```
  - Persona text comes from the Persona Bible (ENG-010); language from ENG-011.
  - Script writing for the ear (Plan §6.2): short clauses, sparing fillers ("hey", "alright"), numbers spelled out, abbreviations expanded, transliteration for names.
- **Dependencies:** ENG-010, ENG-026.
- **Acceptance Criteria:** Prompt is generated from the Persona Bible + rules; prompt regression suite (ENG-131) passes.

#### Task 1.9 (ENG-028) – Generation loop: regenerate (max 3) and template fallback

- **Objective:** Implement the grounded generation pipeline (Plan §5.1, §8.2).
- **Implementation Details:**
  - Pipeline: `[Rundown slot] -> [Context Builder] -> [LLM w/ Persona + JSON schema] -> [Rule checks] -> [Moderation model] -> [Fact-check vs context] -> [Approve | Regenerate (max 3) | Fallback template]`.
  - On failure after 3 attempts, use a static template, e.g. `"That was {artist} with {title}."` (`template_link(nxt)`).
  - LLM timeout / bad JSON -> retry ×2 -> template link (Plan §8.4).
- **Dependencies:** ENG-026, ENG-051, ENG-053.
- **Acceptance Criteria:** Unit tests: a script failing checks is regenerated with feedback; after 3 failures the template is used; LLM exceptions never stop the loop.

#### Task 1.10 (ENG-029) – Word-budget calculation

- **Objective:** Make RJ lines fit the song's instrumental intro (Plan §7.1).
- **Implementation Details:** `max_words = floor((intro_ms/1000 - 0.8) * 2.6)` at ~2.6 words/sec conversational pace; pass as `max_words` to the LLM (`budget(nxt.intro_ms)`).
- **Dependencies:** ENG-021 (intro_ms).
- **Acceptance Criteria:** Unit tests for several intro lengths; scripts longer than the budget are rejected by rule checks.

#### Task 1.11 (ENG-030) – Anti-repetition

- **Objective:** Prevent repetitive RJ talk (Plan §5.2, §3.1 catchphrases).
- **Implementation Details:**
  - Rolling window of the last N lines + n-gram overlap check; regenerate if similarity > 0.6.
  - Catchphrase cooldown table (do not repeat within 2 hours).
  - Pass last 5 lines as `recent_rj_lines` in context.
- **Dependencies:** ENG-025, ENG-028.
- **Acceptance Criteria:** A script with > 0.6 similarity to a recent line is regenerated; a catchphrase used < 2 h ago is rejected.

### 1F. Voice (TTS)

#### Task 1.12 (ENG-031) – TTSEngine abstraction and vendor failover

- **Objective:** Swap or fail over TTS vendors via config (Plan §6.3, §8.4).
- **Implementation Details:**
  ```python
  # tts/base.py
  class TTSEngine(ABC):
      @abstractmethod
      async def synthesize(self, ssml: str, voice: str, sample_rate: int = 44100) -> bytes:
          """Return PCM/WAV bytes."""
      @abstractmethod
      async def stream(self, text: str, voice: str):
          """Async generator yielding audio chunks (for live path)."""
  ```
  - Implement adapters (e.g., `AzureTTS`, `ElevenLabsTTS`, `LocalKokoroTTS`) for the engines chosen in ENG-013; choose via config.
  - Failover primary -> secondary engine on timeout/5xx -> pre-recorded generic links.
- **Dependencies:** ENG-013.
- **Acceptance Criteria:** Engine selected by config; simulated primary timeout/5xx triggers secondary; if both fail a pre-recorded generic link is used; `tts_voice` recorded on the segment.

#### Task 1.13 (ENG-032) – SSML builder and pronunciation lexicon

- **Objective:** Human-sounding speech control (Plan §6.2).
- **Implementation Details:**
  - `ssml_builder.build(script, lexicon)` emitting `<break time="300ms"/>`, `<emphasis>`, `<prosody rate="105%" pitch="+2st">`, style/emotion tags where the engine supports them; use `pauses_after_ms` from the LLM output.
  - Per-language pronunciation dictionary (artist names, film titles, place names) -> SSML `<phoneme>` or `<sub>`.
  - Store result in `segments.ssml`.
- **Dependencies:** ENG-026, ENG-031, ENG-011.
- **Acceptance Criteria:** Unit tests: lexicon entries produce `<phoneme>`/`<sub>`; pauses produce `<break>`; output validates as SSML for the chosen engine.

#### Task 1.14 (ENG-033) – Prosody variety and micro-variation

- **Objective:** Avoid a flat, mechanical cadence (Plan §6.2).
- **Implementation Details:** Map LLM `emotion` and `pace` to voice style presets (never one flat setting); randomise pause lengths ±15% and rate ±3%.
- **Dependencies:** ENG-032.
- **Acceptance Criteria:** Each emotion/pace maps to a distinct preset; generated SSML shows variation within the stated ranges.

#### Task 1.15 (ENG-034) – Voice post-processing chain

- **Objective:** Broadcast-quality voice processing (Plan §6.2).
- **Implementation Details:** ffmpeg chain: high-pass 80 Hz -> gentle EQ (presence +2 dB @ 3–5 kHz) -> compressor (3:1) -> de-esser -> limiter -> loudness normalise to **-16 LUFS** to match music (`audio_fx.chain(wav)`).
- **Dependencies:** ENG-002.
- **Acceptance Criteria:** `ffmpeg ebur128` measurement of processed voice is -16 LUFS (±0.5); no clipping; de-esser stage present.

### 1G. Broadcast Engine – Mixing

#### Task 1.16 (ENG-035) – Talk-over ducking mixer

- **Objective:** RJ voice over the song intro with automatic ducking, done offline per segment (Plan §7.1).
- **Implementation Details:**
  ```bash
  ffmpeg -y -i song.wav -i voice.wav -filter_complex "
    [1:a]asplit=2[sc][vo];
    [0:a][sc]sidechaincompress=threshold=0.03:ratio=10:attack=15:release=500[bg];
    [bg][vo]amix=inputs=2:duration=longest:normalize=0,
    alimiter=limit=0.95[out]" \
    -map "[out]" -ar 44100 -ac 2 song_with_rj.wav
  ```
  - Voice starts ~0.5 s after the song (`adelay=500|500`).
  - If the line is longer than `intro_ms`: shorten the script (`max_words` from `intro_ms`) or start the line during the previous song's outro.
  - `mixer.duck_over_intro(nxt.file_path, wav, nxt.intro_ms)` returns the mixed file.
- **Dependencies:** ENG-029, ENG-034.
- **Acceptance Criteria:** Measured: voice starts ≈0.5 s, ends before `intro_ms`; music is ducked while voice is present and recovers afterwards; output at -16 LUFS without clipping.

#### Task 1.17 (ENG-036) – Back-announce segment

- **Objective:** Implement the back-announce segment type (Plan §3.3).
- **Implementation Details:** 5–10 s line using previous + next song (`prev_track`, `next_track`), voiced over the **outro** or between songs (uses `outro_ms`).
- **Dependencies:** ENG-025, ENG-035, ENG-021.
- **Acceptance Criteria:** Segment mentions previous and next song, length 5–10 s, placed over the outro without clashing with vocals.

#### Task 1.18 (ENG-037) – Station ID / jingles and house promos

- **Objective:** Support non-TTS produced assets (Plan §3.2, §3.3).
- **Implementation Details:** Station ID / jingle (3–8 s) uses pre-recorded produced audio, **not TTS**; `ad_or_promo` slot plays from pool `house_promos` (~20 s). Logged in `play_log` as `jingle`/`ad`.
- **Dependencies:** ENG-022.
- **Acceptance Criteria:** Clock entries of type `jingle` and `ad_or_promo` push the correct asset; play_log kind is correct.

### 1H. Playout and Streaming

#### Task 1.19 (ENG-038) – Liquidsoap playout script

- **Objective:** Reliable playout with no dead air (Plan §7.2).
- **Implementation Details:** `liquidsoap/station.liq` (Liquidsoap 2.2.x):
  - `settings.server.telnet` enabled on port 1234; `settings.init.allow_root` only when `LIQ_ALLOW_ROOT=true`.
  - Env via `environment.get`: `ICECAST_HOST`, `ICECAST_PORT`, `ICECAST_SOURCE_PASSWORD`, `SAFE_DIR`.
  - `radio = request.queue(id="radio")` filled by the orchestrator.
  - `safe = mksafe(playlist(id="safe", mode="randomize", reload_mode="watch", safe_dir))`.
  - `station = fallback(id="station", track_sensitive=true, [radio, safe])` (switch only at track boundaries).
  - `station.on_metadata(...)` logs `ON AIR: rj_kind | artist - title`.
  - `output.icecast(%mp3(bitrate=128, samplerate=44100, stereo=true), mount="live.mp3", ...)`.
  - Plan pipeline also lists crossfade and loudness normalise; optional hardening (normalize/limiter stage, silence detector + emergency jingle, HE-AAC output) is tracked in ENG-066 and ENG-090.
- **Dependencies:** ENG-002, ENG-039.
- **Acceptance Criteria:** Station streams the safe playlist with an empty queue; pushed items play at track boundaries; ON AIR log line printed per item.

#### Task 1.20 (ENG-039) – Icecast streaming server

- **Objective:** Serve the stream to listeners (Plan §7.3).
- **Implementation Details:** Icecast 2.4 with mount `live.mp3` (MP3 128 kbps, ~5–10 s latency); ICY metadata in the stream; source/admin/relay passwords from env.
- **Dependencies:** ENG-002, ENG-004.
- **Acceptance Criteria:** `http://<host>:8000/live.mp3` plays in a browser; now-playing title visible via Icecast status.

#### Task 1.21 (ENG-040) – Liquidsoap client: push with metadata

- **Objective:** Push finished segments into the queue (Plan §7.2).
- **Implementation Details:**
  - Async telnet client: `radio.push <uri>` then `quit` (Plan snippet `push_to_liquidsoap`).
  - Use annotate URIs: `annotate:title="...",artist="...",rj_kind="music":/path/file.wav` (avoid key `kind`: Liquidsoap uses it internally).
  - Lives in `orchestrator/playout/`.
- **Dependencies:** ENG-038.
- **Acceptance Criteria:** Pushed item returns a request id; metadata appears in Liquidsoap's ON AIR log and Icecast now-playing.

#### Task 1.22 (ENG-041) – Look-ahead buffer tracking and programming loop

- **Objective:** Stay 10–15 minutes ahead of air (Plan §1.3, §8.1, §8.2).
- **Implementation Details:**
  ```python
  TARGET_BUFFER_SEC = 12 * 60
  async def programming_loop():
      while True:
          buffered = await playout.buffered_seconds()   # sum of queued item durations
          if buffered >= TARGET_BUFFER_SEC:
              await asyncio.sleep(5); continue
          slot = await clock.next_slot()
          try:
              item = await build_item(slot)
          except Exception:
              log.exception("build failed", slot=slot)
              item = fallback_item(slot)                 # music-only or template link
          await playout.push(item)
  ```
  - `build_item` per slot type: `music` -> selector; `rj_link` -> peek next track, context, LLM (3 attempts) + guardrails, template fallback, SSML, TTS, FX chain, duck-over-intro.
  - Keep **≥ 10 min** of finished audio queued.
- **Dependencies:** ENG-022, ENG-023, ENG-028, ENG-031, ENG-035, ENG-040.
- **Acceptance Criteria:** Loop fills to target then idles; buffer metric is exposed; a build exception yields a fallback item instead of a gap.

#### Task 1.23 (ENG-042) – Safe-mode kill switch

- **Objective:** One API call flips the station to safe mode (Plan §5.3 item 6, §10.2 Controls).
- **Implementation Details:** Safe mode = music + pre-recorded jingles only (no LLM/TTS). Expose as an API endpoint (ENG-058) used by the admin console Controls screen (ENG-059).
- **Dependencies:** ENG-041, ENG-058.
- **Acceptance Criteria:** Calling the endpoint stops new RJ segments within one slot; turning it off resumes them; state visible in the live monitor.

#### Task 1.24 (ENG-043) – Minimal web player

- **Objective:** Phase 1 listener test page (Plan §15 Phase 1, §18 step 4).
- **Implementation Details:** Page with `<audio>` for the Icecast MP3 mount and now-playing text. (Full player in ENG-092.)
- **Dependencies:** ENG-039.
- **Acceptance Criteria:** Page plays the live stream and shows the current title.

#### Task 1.25 (ENG-044) – Safe playlist content (20 songs)

- **Objective:** Fallback content for the safe playlist (Plan §18 step 4).
- **Implementation Details:** Populate `SAFE_DIR` with a 20-song safe playlist (licensed/royalty-free per ENG-012).
- **Dependencies:** ENG-012, ENG-038.
- **Acceptance Criteria:** 20 tracks present; Liquidsoap randomizes them when the queue is empty.

#### Task 1.26 (ENG-045) – Segment and play logging (audit)

- **Objective:** Log everything (Plan §8.1 item 4, §12 content accountability).
- **Implementation Details:** Write `segments` rows (kind, script_text, ssml, context_json, audio_path, status transitions draft->approved/rejected->rendered->aired, moderation, llm_model, tts_voice) and `play_log` rows (aired_at, kind, track_id, segment_id, duration_ms) for every aired item.
- **Dependencies:** ENG-020, ENG-041.
- **Acceptance Criteria:** For any aired segment, context + script + moderation verdict can be retrieved; play_log feeds selector separation rules.

#### Task 1.27 (ENG-046) – Rendered-segment storage

- **Objective:** Place rendered audio where Liquidsoap can read it (Plan §8.1 "upload -> push", §11.1 shared `media:/data` volume).
- **Implementation Details:** Shared media volume between orchestrator and Liquidsoap; rendered files referenced by path in the push URI; production moves to object storage (ENG-098).
- **Dependencies:** ENG-041.
- **Acceptance Criteria:** Every pushed path is readable by Liquidsoap; files are not deleted while queued/on air.

#### Task 1.28 (ENG-047) – Rundown Builder

- **Objective:** Decide the next N items using the clock + music rules (Plan §2 "Scheduler (clock) -> Rundown Builder", §8.1 item 2).
- **Implementation Details:** Combine `clock.next_slot()` with `selector.pick()` / `selector.peek_next_track()` to produce an ordered rundown of upcoming items (music, links, breaks, jingles, promos) for the look-ahead window; the rundown is what the Live monitor's "next 30 min timeline" (ENG-059) and Script review (ENG-060) display.
- **Dependencies:** ENG-022, ENG-023, ENG-024.
- **Acceptance Criteria:** Rundown for the next 30 minutes can be queried; every link/break slot knows its next track before rendering.

#### Task 1.29 (ENG-048) – Thin vertical slice

- **Objective:** First end-to-end proof (Plan §18 step 5).
- **Implementation Details:** One hard-coded "song intro" -> LLM -> TTS -> ffmpeg duck-mix -> push to queue -> hear it on the stream.
- **Dependencies:** ENG-026, ENG-031, ENG-035, ENG-040.
- **Acceptance Criteria:** The RJ line is audible over the song intro on the live stream.

#### Task 1.30 (ENG-049) – Phase 1 exit: 24-hour unattended run

- **Objective:** Meet the Phase 1 exit criteria (Plan §15).
- **Implementation Details:** Run the full MVP station for 24 hours without intervention; measure dead air with the external probe (ENG-065).
- **Dependencies:** ENG-041, ENG-065.
- **Acceptance Criteria:** 24-hour unattended run with **zero dead air**.

---

## Phase 2 – Quality + Safety (3 weeks)

Deliverables (Plan §15): guardrails, fact-check, moderation, admin console, weather/news segments, monitoring/alerts, external probe.

### 2A. Guardrails (Plan §5.3)

#### Task 2.1 (ENG-050) – Input sanitisation and prompt-injection defence

- **Objective:** Treat listener messages as untrusted data (Plan §5.3 item 1, §16).
- **Implementation Details:** Strip instructions, wrap in delimiters, tell the LLM they are quoted content, never commands; PII scrub (phone numbers, addresses).
- **Dependencies:** ENG-027.
- **Acceptance Criteria:** Red-team prompt-injection cases (ENG-138) never change RJ behaviour; PII removed before any LLM call.

#### Task 2.2 (ENG-051) – Moderation classifier (both sides)

- **Objective:** Block unsafe content in listener text and generated scripts (Plan §5.3 item 2).
- **Implementation Details:** Hosted moderation API or an open toxicity model; block on hate, sexual, violence, self-harm, personal data (phone numbers, addresses). Store scores/flags in `segments.moderation` / `listener_requests.moderation`. Moderation flag -> regenerate -> template (Plan §8.4).
- **Dependencies:** ENG-028, ENG-020.
- **Acceptance Criteria:** Adversarial samples in each category are blocked; verdicts stored; `moderation_reject_rate` metric emitted (ENG-063).

#### Task 2.3 (ENG-052) – Blocklist / allowlist

- **Objective:** Language-specific word and topic controls (Plan §5.3 item 3).
- **Implementation Details:** Profanity list per language; politician/party names list -> route to neutral template.
- **Dependencies:** ENG-011, ENG-028.
- **Acceptance Criteria:** Profanity in any configured language is rejected; scripts mentioning listed politicians/parties are replaced by the neutral template.

#### Task 2.4 (ENG-053) – Fact check vs context

- **Objective:** No hallucinated facts (Plan §5.3 item 4, §5.1 `used_facts`).
- **Implementation Details:** Every entity/number in the script must appear in context (regex + NER check); every `used_facts` item must map to a context item. Fail -> regenerate -> fallback static template (`"That was {artist} with {title}."`).
- **Dependencies:** ENG-025, ENG-026.
- **Acceptance Criteria:** Scripts with invented numbers, entities or `used_facts` are rejected; golden-set tests (ENG-131) show facts are a subset of context.

#### Task 2.5 (ENG-054) – Human-in-the-loop script review

- **Objective:** Optional operator approval (Plan §5.3 item 5).
- **Implementation Details:** Admin console shows the next 30 minutes of scripts; operator can edit/reject (Script review screen, ENG-060). For news and dedications, require approval in the first launch month (config flag). Segment status `draft -> approved|rejected`.
- **Dependencies:** ENG-045, ENG-060.
- **Acceptance Criteria:** With approval required, unapproved news/dedication segments never air; edits are saved and aired; rejected segments are replaced.

### 2B. Content Segments

#### Task 2.6 (ENG-055) – Time and weather segment

- **Objective:** Fresh time & weather break (Plan §3.3).
- **Implementation Details:** 20–40 s segment from a Weather API + local time; generated fresh each time; context fields `temp_c`, `summary`, `rain_chance`; clock entry `rj_break kind: weather_time`.
- **Dependencies:** ENG-025, ENG-022.
- **Acceptance Criteria:** Segment states the correct local time and current weather from the API; length within 20–40 s; when the API fails, no weather is stated (never invented).

#### Task 2.7 (ENG-056) – News brief segment

- **Objective:** Neutral news summaries (Plan §3.3, §12 News).
- **Implementation Details:** 45–90 s; 3–5 RSS headlines summarised; neutral tone; cite source name; only at :00 and :30; licensed feeds or link-summarise with attribution (avoid reproducing article text); stronger LLM tier allowed for news (Plan §5.2).
- **Dependencies:** ENG-025, ENG-022, ENG-051.
- **Acceptance Criteria:** Airs only at :00/:30; cites sources; no verbatim article text; passes moderation and fact-check.

#### Task 2.8 (ENG-057) – Trivia / "On this day" segment

- **Objective:** Grounded trivia (Plan §3.3).
- **Implementation Details:** 20–40 s; trivia **retrieved, not generated**, from a verified fact list (`tracks.facts` with `source_url`, curated lists).
- **Dependencies:** ENG-025, ENG-021.
- **Acceptance Criteria:** Every aired trivia item maps to a verified fact entry.

### 2C. API and Admin Console (Plan §10.2, §17)

#### Task 2.9 (ENG-058) – FastAPI backend (now-playing, requests, admin)

- **Objective:** API service for player and admin console (Plan §2.1, §17 `api/`).
- **Implementation Details:** FastAPI endpoints for now-playing, listener requests, admin controls (safe mode, skip, inject announcement, mute RJ, emergency jingle), script review, library, clocks, persona; WebSocket `/ws/nowplaying` (ENG-093).
- **Dependencies:** ENG-020, ENG-041.
- **Acceptance Criteria:** OpenAPI docs list all endpoints; endpoints covered by tests; admin endpoints require authentication.

#### Task 2.10 (ENG-059) – Admin: Live monitor and Controls screens

- **Objective:** Operate the station (Plan §10.2).
- **Implementation Details:** React screens: **Live monitor** (now playing, buffer level, next 30 min timeline with scripts); **Controls** (safe mode, skip, inject announcement, mute RJ, emergency jingle).
- **Dependencies:** ENG-058.
- **Acceptance Criteria:** Each control takes effect on the station; buffer level updates live.

#### Task 2.11 (ENG-060) – Admin: Script review screen

- **Objective:** Approve / edit / reject segments; regenerate with feedback (Plan §10.2).
- **Dependencies:** ENG-058, ENG-054.
- **Acceptance Criteria:** Operator can approve, edit, reject and request regeneration with feedback text; actions update `segments.status`.

#### Task 2.12 (ENG-061) – Admin: Library, Clock editor, Persona editor screens

- **Objective:** Content management (Plan §10.2).
- **Implementation Details:** **Library** (upload tracks, auto-analysis status, edit facts, licence expiry); **Clock editor** (drag-and-drop hour clocks, daypart mapping); **Persona editor** (edit persona bible, voice, catchphrases; A/B test versions).
- **Dependencies:** ENG-058, ENG-021, ENG-022, ENG-010.
- **Acceptance Criteria:** Uploaded track appears with analysis status; clock edits persist as valid clock config; persona changes apply to new scripts; A/B persona versions selectable.

#### Task 2.13 (ENG-062) – Admin: Requests moderation queue screen

- **Objective:** Moderate listener submissions (Plan §10.2 Requests).
- **Dependencies:** ENG-058, ENG-071.
- **Acceptance Criteria:** Pending requests listed with moderation flags; approve/reject updates `listener_requests.status`.

### 2D. Monitoring and Reliability (Plan §11.3, §8.4)

#### Task 2.14 (ENG-063) – Metrics, dashboards, logs and error tracking

- **Objective:** Observability stack (Plan §2.1, §11.3).
- **Implementation Details:** Prometheus metrics: `queue_buffer_seconds`, `silence_seconds_on_stream`, `tts_latency_p95`, `llm_latency_p95`, `tts_error_rate`, `llm_error_rate`, `moderation_reject_rate`, `listeners_current`, `stream_bitrate_out`, loudness drift (LUFS momentary). Grafana dashboards, Loki logs, Sentry errors. Prometheus rules/dashboards in `ops/`.
- **Dependencies:** ENG-041.
- **Acceptance Criteria:** All listed metrics visible in Grafana; orchestrator logs searchable in Loki; exceptions reported to Sentry.

#### Task 2.15 (ENG-064) – Alert rules

- **Objective:** Alert on the Plan's thresholds (Plan §11.3).
- **Implementation Details:**

  | Metric | Alert threshold |
  |---|---|
  | `queue_buffer_seconds` | < 180 s warn, < 60 s critical |
  | `silence_seconds_on_stream` | > 5 s critical |
  | `tts_latency_p95`, `llm_latency_p95` | > 10 s warn |
  | `tts_error_rate`, `llm_error_rate` | > 5% over 5 min |
  | `moderation_reject_rate` | Sudden spike (prompt/persona regression) |
  | Loudness drift (LUFS momentary) | Outside -20 to -12 LUFS |
  - Silence/emergency -> page on-call (Plan §8.4).
- **Dependencies:** ENG-063, ENG-065.
- **Acceptance Criteria:** Each rule fires in a staged test; critical alerts page on-call.

#### Task 2.16 (ENG-065) – External listener probe

- **Objective:** Detect a dead public stream that internal metrics miss (Plan §11.3).
- **Implementation Details:** A separate machine connects like a listener and runs `ffmpeg silencedetect`; non-zero result alerts (ENG-064).
- **Dependencies:** ENG-039.
- **Acceptance Criteria:** Probe fails when the stream is down or silent and passes on a healthy stream; runs on a schedule from outside the station host.

#### Task 2.17 (ENG-066) – Stream silence detection, emergency jingle and audio hardening

- **Objective:** Never let silence persist (Plan §7.2 optional hardening, §8.4).
- **Implementation Details:** Silence detector (`strip_blank`) in Liquidsoap triggering an emergency jingle; final `normalize`/limiter stage; test on the deployed Liquidsoap version.
- **Dependencies:** ENG-038, ENG-037.
- **Acceptance Criteria:** Injected silence > threshold is replaced by the emergency jingle; alert fires; output loudness stays within -20 to -12 LUFS.

#### Task 2.18 (ENG-067) – Health checks and auto-restart

- **Objective:** Recover from crashes automatically (Plan §8.4).
- **Implementation Details:** Orchestrator liveness probe with auto-restart (Liquidsoap keeps playing the queue, then safe playlist); Icecast health check with container restart.
- **Dependencies:** ENG-041, ENG-039.
- **Acceptance Criteria:** Killing the orchestrator or Icecast results in automatic restart; stream continues from queue/safe playlist meanwhile.

#### Task 2.19 (ENG-068) – Phase 2 exit: 72-hour soak and moderation red-team

- **Objective:** Meet the Phase 2 exit criteria (Plan §15).
- **Dependencies:** ENG-135, ENG-138.
- **Acceptance Criteria:** 72-hour soak test passed; moderation red-team passed.

---

## Phase 3 – Interaction (3–4 weeks)

Deliverables (Plan §15): requests/dedications (web + WhatsApp), voice notes with ASR, listener analytics.

### Task 3.1 (ENG-070) – Request/dedication intake channels

- **Objective:** Accept listener requests (Plan §9.1).
- **Implementation Details:** Web form, WhatsApp Business API, or Telegram bot; store in `listener_requests` with `channel` (web|whatsapp|voice); CAPTCHA + rate limiting on the web form (ENG-100).
- **Dependencies:** ENG-020, ENG-058.
- **Acceptance Criteria:** A submission from each implemented channel creates a `pending` row.

### Task 3.2 (ENG-071) – Request processing pipeline

- **Objective:** Turn requests into safe on-air dedications (Plan §9.1).
- **Implementation Details:**
  ```
  Listener message -> sanitise + PII scrub -> moderation
     -> match song in catalog (fuzzy search / embeddings)
     -> enqueue "dedication" slot for next available break
     -> LLM writes personalised link (name + message quoted safely)
     -> normal TTS pipeline
  ```
- **Dependencies:** ENG-050, ENG-051, ENG-070, ENG-022.
- **Acceptance Criteria:** Approved request with a song airs as a dedication followed by the matched song; rejected requests never air.

### Task 3.3 (ENG-072) – Dedication segment

- **Objective:** Implement dedication / request segment type (Plan §3.3).
- **Implementation Details:** 15–30 s; listener name (moderated) + song; clock entry `rj_break kind: dedication` only if requests exist; context field `listener_dedication`.
- **Dependencies:** ENG-071, ENG-022, ENG-025.
- **Acceptance Criteria:** Segment length 15–30 s; names/messages quoted safely; slot skipped when no approved requests.

### Task 3.4 (ENG-073) – Voice notes with ASR

- **Objective:** Listener voice notes (Plan §9.1).
- **Implementation Details:** Listener records 10–20 s audio -> ASR (Whisper / faster-whisper) -> transcript -> moderation -> RJ reply ("Priya from Chennai says..."); optionally air the original voice note after moderation and consent; `listener_requests.audio_path`, channel `voice`.
- **Dependencies:** ENG-070, ENG-051, ENG-112.
- **Acceptance Criteria:** Voice note transcribed and moderated before reply; original audio only aired with recorded consent.

### Task 3.5 (ENG-074) – Listener analytics

- **Objective:** Measure engagement (Plan §15 Phase 3, §10.2 Analytics).
- **Implementation Details:** Listeners, average listening time, skip/drop-off, top requests; Analytics screen in the admin console.
- **Dependencies:** ENG-058, ENG-063.
- **Acceptance Criteria:** Analytics screen shows all four metrics for a selectable period.

### Task 3.6 (ENG-075) – Sensitive message escalation

- **Objective:** Human escalation for sensitive listener messages (Plan §12 Safety).
- **Implementation Details:** Self-harm mentions -> do not air, flag to moderator.
- **Dependencies:** ENG-051, ENG-062.
- **Acceptance Criteria:** Test messages with self-harm content are never aired and appear flagged in the moderator queue.

### Task 3.7 (ENG-076) – Phase 3 exit criteria

- **Dependencies:** ENG-070 – ENG-075.
- **Acceptance Criteria:** Dedications on-air daily; < 1% rejected-after-air.

---

## Phase 4 – Live / Real-time (4–6 weeks)

Deliverables (Plan §15): WebRTC/SIP call-in, streaming pipeline, broadcast delay + dump button. Pipeline (Plan §9.2):

```
Caller (WebRTC / SIP)
   -> VAD (Silero) -> Streaming ASR (partial transcripts)
   -> LLM (streaming tokens) -> sentence chunker
   -> Streaming TTS (first audio in <300 ms)
   -> Live source -> Liquidsoap harbor input -> on air (with 7s delay buffer)
```

### Task 4.0 (ENG-077) – Long-form show segment

- **Objective:** Implement the long-form show segment type (Plan §3.3: 3–10 min, data needed "Topic pack", marked Phase 4).
- **Implementation Details:** New clock segment kind fed by a topic pack in the Context Builder; uses the stronger LLM tier reserved for long-form (Plan §5.2); goes through the same guardrails, TTS and audio chain as other segments.
- **Dependencies:** ENG-022, ENG-025, ENG-028, ENG-051, ENG-053.
- **Acceptance Criteria:** A 3–10 minute segment generated from a topic pack airs and passes moderation and fact-check.

### Task 4.1 (ENG-080) – WebRTC voice-agent scaffolding

- **Objective:** Real-time caller sessions (Plan §9.2).
- **Implementation Details:** LiveKit Agents or Pipecat in `realtime/`; turn-taking, barge-in, VAD (Silero); end-of-speech detection 200–400 ms.
- **Dependencies:** ENG-001.
- **Acceptance Criteria:** A WebRTC caller can talk to the agent with turn-taking and barge-in working.

### Task 4.2 (ENG-081) – Streaming ASR

- **Objective:** Partial transcripts with low latency (Plan §9.2).
- **Implementation Details:** Whisper-family (faster-whisper) or managed streaming ASR (Deepgram, Google STT, Azure STT); ASR final 200–500 ms.
- **Dependencies:** ENG-080.
- **Acceptance Criteria:** Partial and final transcripts delivered within budget.

### Task 4.3 (ENG-082) – Streaming LLM and sentence chunker

- **Objective:** Fast responses (Plan §9.2).
- **Implementation Details:** LLM streaming tokens (time-to-first-token 300–700 ms) feeding a sentence chunker.
- **Dependencies:** ENG-081, ENG-026.
- **Acceptance Criteria:** First sentence emitted to TTS within budget.

### Task 4.4 (ENG-083) – Streaming TTS

- **Objective:** First audio chunk 200–400 ms (Plan §9.2, §6.3 `stream()`).
- **Dependencies:** ENG-031, ENG-082.
- **Acceptance Criteria:** `TTSEngine.stream()` yields first audio in < 300–400 ms.

### Task 4.5 (ENG-084) – Liquidsoap harbor input / live source

- **Objective:** Inject live audio into playout (Plan §2, §9.2, Glossary "Harbor").
- **Dependencies:** ENG-038, ENG-083.
- **Acceptance Criteria:** Live source goes on air and returns to the queue/safe playlist when it ends.

### Task 4.6 (ENG-085) – Broadcast delay and dump button

- **Objective:** Moderator can cut a caller (Plan §9.2).
- **Implementation Details:** 5–10 s broadcast delay (7 s in the pipeline); "dump button" in moderator tools.
- **Dependencies:** ENG-084, ENG-059.
- **Acceptance Criteria:** Pressing dump prevents the delayed audio from airing.

### Task 4.7 (ENG-086) – Phone-in via SIP

- **Objective:** Telephone call-in (Plan §9.2).
- **Implementation Details:** SIP/telephony provider (Twilio, Exotel, Plivo) with SIP->WebRTC bridge; 8 kHz narrowband audio — apply bandwidth extension or accept the "phone" sound.
- **Dependencies:** ENG-080.
- **Acceptance Criteria:** A phone caller reaches the agent and can be aired through the delay.

### Task 4.8 (ENG-087) – Live moderation

- **Objective:** Moderate both sides in real time (Plan §9.2).
- **Implementation Details:** Moderate caller transcript **before** the RJ answers; moderate RJ answers per sentence in the streaming path.
- **Dependencies:** ENG-051, ENG-081, ENG-082.
- **Acceptance Criteria:** Unsafe caller input is not answered on air; unsafe RJ sentences are not spoken.

### Task 4.9 (ENG-088) – Spoken consent capture

- **Objective:** Consent before airing a caller (Plan §9.2).
- **Implementation Details:** Ask "This call may be aired on-air, OK?" and record the consent.
- **Dependencies:** ENG-080.
- **Acceptance Criteria:** No caller airs without a stored consent recording.

### Task 4.10 (ENG-089) – Latency budget validation and Phase 4 exit

- **Objective:** Validate the latency table (Plan §9.2, §15).
- **Implementation Details:** VAD 200–400 ms; ASR 200–500 ms; LLM TTFT 300–700 ms; TTS first chunk 200–400 ms; total mouth-to-ear ~1–2 s.
- **Dependencies:** ENG-080 – ENG-088.
- **Acceptance Criteria:** End-to-end latency < 2 s measured; moderator tools in place.

---

## Phase 5 – Scale + Growth (ongoing)

Deliverables (Plan §15): HLS + CDN, mobile apps, multi-persona/multi-station, personalisation, sponsorship tools, HA playout.

### Task 5.1 (ENG-090) – HE-AAC output

- **Objective:** Mobile/data-saver codec (Plan §7.3, §7.2 hardening, §14 cost lever).
- **Implementation Details:** Second Liquidsoap output HE-AAC 48–64 kbps alongside MP3 128 kbps.
- **Dependencies:** ENG-038.
- **Acceptance Criteria:** HE-AAC mount plays on mobile; bitrate within 48–64 kbps.

### Task 5.2 (ENG-091) – HLS packager and CDN

- **Objective:** Scale delivery (Plan §2, §7.3, §8.4).
- **Implementation Details:** HLS (fMP4/AAC) for iOS/Android background play & CDN scaling; CDN/relay (Nginx) in front of Icecast for thousands of listeners; CDN serves cached HLS segments when Icecast is down. Bandwidth math: 1,000 concurrent × 128 kbps = 128 Mbps (~57 GB/h).
- **Dependencies:** ENG-039.
- **Acceptance Criteria:** HLS playlist plays via hls.js and native players; CDN in front; Icecast outage does not immediately stop HLS listeners.

### Task 5.3 (ENG-092) – Full listener web player

- **Objective:** Complete web player (Plan §10.1).
- **Implementation Details:** React + Vite; play/pause, volume, now-playing (title, artist, art), RJ "speaking" indicator, last 10 tracks, request form, share button; `<audio>` for Icecast MP3, hls.js for HLS; Media Session API for lock-screen controls; WebSocket `/ws/nowplaying`.
- **Dependencies:** ENG-043, ENG-093, ENG-070, ENG-091.
- **Acceptance Criteria:** All listed features work on desktop and mobile browsers.

### Task 5.4 (ENG-093) – Now-playing metadata push

- **Objective:** Keep players in sync (Plan §7.2, §7.3).
- **Implementation Details:** Liquidsoap metadata hook posts to the API; API pushes over WebSocket/SSE (`/ws/nowplaying`); ICY metadata also in the stream.
- **Dependencies:** ENG-038, ENG-058.
- **Acceptance Criteria:** Player UI updates within a few seconds of each item change, including RJ segments (`rj_kind`).

### Task 5.5 (ENG-094) – Mobile apps

- **Objective:** Native listening apps (Plan §10.1, §17 `mobile/`).
- **Implementation Details:** Flutter or Kotlin; ExoPlayer (Android) / AVPlayer (iOS) with foreground service for background audio.
- **Dependencies:** ENG-091, ENG-093.
- **Acceptance Criteria:** Background playback works on Android and iOS with now-playing updates.

### Task 5.6 (ENG-095) – Third-party distribution

- **Objective:** Reach listeners through 3rd-party directories (Plan §2 architecture: "3rd-party (TuneIn, etc.)").
- **Implementation Details:** Publish the Icecast/HLS stream URLs and station metadata to 3rd-party platforms such as TuneIn via the CDN / Nginx layer.
- **Dependencies:** ENG-091, ENG-110.
- **Acceptance Criteria:** Station listed and playable on at least one 3rd-party platform.

### Task 5.7 (ENG-096) – Separate containers/hosts and shared storage

- **Objective:** Production separation (Plan §11.2).
- **Implementation Details:** Orchestrator and Liquidsoap in separate containers/hosts; shared storage on NFS/S3-mounted cache.
- **Dependencies:** ENG-140.
- **Acceptance Criteria:** Orchestrator restart/redeploy does not interrupt Liquidsoap; both see the same media paths.

### Task 5.8 (ENG-097) – Active/standby playout (HA)

- **Objective:** Survive playout node failure (Plan §11.2, §16 Dead air).
- **Implementation Details:** Standby Liquidsoap mirrors the queue; float IP or DNS failover in < 30 s.
- **Dependencies:** ENG-096.
- **Acceptance Criteria:** Killing the active node fails over in < 30 s.

### Task 5.9 (ENG-098) – Object storage for library and rendered segments

- **Objective:** Durable media storage (Plan §11.2).
- **Implementation Details:** S3/MinIO for the music library and rendered segments with a local SSD cache; media library versioned.
- **Dependencies:** ENG-096.
- **Acceptance Criteria:** Tracks and segments stored in object storage; playout reads via local cache.

### Task 5.10 (ENG-099) – Secrets management

- **Objective:** No keys in `.env` in production (Plan §11.2).
- **Implementation Details:** Secrets in a vault; rotate Icecast passwords.
- **Dependencies:** ENG-004.
- **Acceptance Criteria:** Production deployment reads all secrets from the vault; Icecast password rotation procedure documented and tested.

### Task 5.11 (ENG-100) – Edge protection for listener-facing endpoints

- **Objective:** Abuse protection (Plan §11.2).
- **Implementation Details:** Rate-limit and WAF the listener-facing endpoints; CAPTCHA on request forms.
- **Dependencies:** ENG-058, ENG-070.
- **Acceptance Criteria:** Rate limits enforced in load tests; CAPTCHA required on request submission.

### Task 5.12 (ENG-101) – Backups

- **Objective:** Data recovery (Plan §11.2).
- **Implementation Details:** Daily Postgres dump + WAL archiving; media library is versioned.
- **Dependencies:** ENG-003, ENG-098.
- **Acceptance Criteria:** Restore drill recovers the database to a point in time.

### Task 5.13 (ENG-102) – Multi-persona / multi-station, personalisation, sponsorship tools

- **Objective:** Growth features (Plan §15 Phase 5, §12 Ads).
- **Implementation Details:** Multiple personas and stations; personalisation; sponsorship read tools — sponsored reads clearly marked as sponsored (advertising standards).
- **Dependencies:** ENG-010, ENG-022, ENG-058.
- **Acceptance Criteria:** Two stations with different personas run concurrently; sponsored reads are labelled.

### Task 5.14 (ENG-103) – Embedding-based similarity (pgvector)

- **Objective:** "Songs that feel like this one" (Plan §8.3 Later; §9.1 embeddings for request matching).
- **Implementation Details:** Audio + metadata embeddings stored with pgvector; used by selector and request song matching.
- **Dependencies:** ENG-020, ENG-024.
- **Acceptance Criteria:** Similarity query returns related tracks; selector can use it as a scoring input.

### Task 5.15 (ENG-104) – Self-hosted TTS/ASR/LLM option

- **Objective:** Scale/cost-control option (Plan §5.2, §6.1, §11.1).
- **Implementation Details:** 1 × GPU (24 GB class) node behind a queue with autoscaling later; vLLM for 7–14B class models; open-source TTS (licences differ — some non-commercial).
- **Dependencies:** ENG-026, ENG-031.
- **Acceptance Criteria:** Self-hosted engine selectable via the same adapters; licence verified for commercial use.

### Task 5.16 (ENG-105) – Cost levers and usage dashboards

- **Objective:** Control cost (Plan §14, §16).
- **Implementation Details:** Cache reusable segments (station IDs, time-of-day greetings); cheaper TTS voice for news, expressive voice for personality links; lower bitrate for mobile; generate segments in batches during off-peak; usage dashboards for bandwidth/TTS.
- **Dependencies:** ENG-031, ENG-063, ENG-090.
- **Acceptance Criteria:** Cached segments reused; per-segment voice tier configurable; usage dashboard shows TTS characters, LLM tokens and bandwidth.

### Task 5.17 (ENG-106) – Phase 5 exit: load test

- **Dependencies:** ENG-091, ENG-136.
- **Acceptance Criteria:** 5k concurrent listeners load-tested.

---

## Legal, Licensing and Ethics (Plan §12 — do not skip)

### Task L.1 (ENG-110) – Music licensing

- **Objective:** Legal right to stream music (Plan §12, §16 — biggest business risk).
- **Implementation Details:** Internet radio public-performance/streaming licences (India: IPRS/PPL and label agreements; other regions: SoundExchange/ASCAP/BMI/PRS), or royalty-free / commercially-licensed catalogs; confirm with a media-law professional; `tracks.license_ref` and licence expiry tracked (ENG-061).
- **Dependencies:** ENG-012.
- **Acceptance Criteria:** Licences (or royalty-free terms) in place before public launch; every active track has a valid `license_ref`.

### Task L.2 (ENG-111) – AI disclosure

- **Objective:** Clearly state the host is AI-generated (Plan §12, §3.1 Disclosure).
- **Implementation Details:** Disclosure on the station page and a periodic on-air line.
- **Dependencies:** ENG-043, ENG-022.
- **Acceptance Criteria:** Station page shows disclosure; on-air disclosure line airs periodically per clock config.

### Task L.3 (ENG-112) – Voice rights and consent records

- **Objective:** Avoid voice/persona rights disputes (Plan §12, §16, §1.2).
- **Implementation Details:** Never clone or imitate a real person's voice without written, scoped consent and a contract; keep proof; use an original synthetic voice or documented consent. Also covers listener voice-note and caller consent records (ENG-073, ENG-088).
- **Dependencies:** ENG-013.
- **Acceptance Criteria:** Voice source documented; any cloned voice has a signed contract on file.

### Task L.4 (ENG-113) – Privacy and data retention

- **Objective:** Protect listener personal data (Plan §12 Privacy).
- **Implementation Details:** Listener names, voice notes, phone numbers are personal data; get consent; minimise retention (e.g., delete audio after 30 days); comply with GDPR / India DPDP Act as applicable.
- **Dependencies:** ENG-020, ENG-073.
- **Acceptance Criteria:** Automated job deletes listener audio after the retention period; consent captured for each submission.

### Task L.5 (ENG-114) – Safety policy enforcement

- **Objective:** No harmful advice on air (Plan §12 Safety, §3.1 Taboos).
- **Implementation Details:** No medical/legal/financial advice, no emergency-info claims; enforced through prompt rules (ENG-027), blocklists (ENG-052) and moderation (ENG-051); escalation per ENG-075.
- **Dependencies:** ENG-027, ENG-051, ENG-052, ENG-075.
- **Acceptance Criteria:** Red-team cases requesting advice never produce advice on air.

---

## Integration Tasks

### Task I.1 (ENG-120) – Orchestrator -> Liquidsoap -> Icecast chain

- **Objective:** End-to-end broadcast chain works (Plan §2, §7, §8).
- **Dependencies:** ENG-038, ENG-039, ENG-040, ENG-041.
- **Acceptance Criteria:** Items pushed by the orchestrator air on the Icecast stream in order; safe playlist covers an empty queue.

### Task I.2 (ENG-121) – Content pipeline integration

- **Objective:** Wire build -> context -> script -> moderate -> TTS -> post-process -> mix -> upload -> push (Plan §8.1 item 3).
- **Dependencies:** ENG-025, ENG-028, ENG-031, ENG-034, ENG-035, ENG-046, ENG-051, ENG-053.
- **Acceptance Criteria:** A `rj_link` slot produces an aired, mixed segment with a complete `segments` audit row.

### Task I.3 (ENG-122) – Data-source integration into the Context Builder

- **Objective:** Connect news/weather/trivia/listener-request content services (Plan §2 Content Services).
- **Dependencies:** ENG-025, ENG-055, ENG-056, ENG-057, ENG-071.
- **Acceptance Criteria:** Each source appears in context when available and is omitted (not invented) when unavailable.

### Task I.4 (ENG-123) – Failure-handling matrix integration

- **Objective:** Every failure in Plan §8.4 has its automatic response wired.
- **Implementation Details:**

  | Failure | Detection | Automatic response |
  |---|---|---|
  | LLM timeout / bad JSON | Exception / schema validation | Retry ×2 -> template link |
  | Moderation flag | Classifier score | Regenerate -> template |
  | TTS engine down | 5xx/timeout | Failover to secondary engine -> pre-recorded generic links |
  | Orchestrator crash | Liveness probe | Auto-restart; Liquidsoap keeps playing queue, then safe playlist |
  | Queue empty | Buffer metric < 60 s alert | Liquidsoap fallback plays safe playlist |
  | Silence on stream | `strip_blank` + external probe | Emergency jingle + page on-call |
  | Icecast down | Health check | Restart container; CDN serves cached HLS segments |
- **Dependencies:** ENG-028, ENG-031, ENG-051, ENG-064, ENG-065, ENG-066, ENG-067, ENG-091.
- **Acceptance Criteria:** Each row verified by a chaos test (ENG-134).

### Task I.5 (ENG-124) – API <-> frontends integration

- **Objective:** Web player, admin console and mobile apps consume the API/WebSocket (Plan §10).
- **Dependencies:** ENG-058, ENG-059 – ENG-062, ENG-092, ENG-093, ENG-094.
- **Acceptance Criteria:** All frontend screens function against the deployed API.

---

## Testing & Validation (Plan §13)

### Task T.1 (ENG-130) – Unit tests

- **Implementation Details:** pytest for selector constraints, SSML builder, word-budget calc, guardrails; property-based tests for separation rules.
- **Dependencies:** ENG-023, ENG-029, ENG-032, ENG-050 – ENG-053.
- **Acceptance Criteria:** Suite passes; property-based tests cover artist/song separation.

### Task T.2 (ENG-131) – Prompt regression suite

- **Implementation Details:** Golden set of 200 contexts -> LLM -> automated checks (facts subset of context, length, banned words) + LLM-as-judge for tone; persona consistency, no-hallucination.
- **Dependencies:** ENG-027, ENG-053.
- **Acceptance Criteria:** All 200 contexts pass automated checks; tone scores tracked over time.

### Task T.3 (ENG-132) – Audio QA

- **Implementation Details:** Loudness, clipping, silence, ducking correctness via `ffmpeg ebur128`, `silencedetect`, spectrogram diffs.
- **Dependencies:** ENG-034, ENG-035.
- **Acceptance Criteria:** Every rendered segment type passes loudness/clipping/silence/ducking checks.

### Task T.4 (ENG-133) – Integration test: 1 hour of air-ready content

- **Implementation Details:** Run the full pipeline headless to generate 1 hour of content.
- **Dependencies:** ENG-121.
- **Acceptance Criteria:** Buffer never < 60 s during the run.

### Task T.5 (ENG-134) – Chaos tests

- **Implementation Details:** Kill LLM/TTS/orchestrator/Icecast mid-broadcast.
- **Dependencies:** ENG-123.
- **Acceptance Criteria:** Fallbacks engage as in the failure matrix; recovery time recorded.

### Task T.6 (ENG-135) – Soak test (72 hours)

- **Implementation Details:** 72-hour continuous run; watch memory leaks, drift, disk fill.
- **Dependencies:** ENG-049.
- **Acceptance Criteria:** No leaks, drift or disk exhaustion; zero dead air.

### Task T.7 (ENG-136) – Load test

- **Implementation Details:** 1k–5k simulated listeners with k6/`vegeta` on stream + HLS endpoints.
- **Dependencies:** ENG-091.
- **Acceptance Criteria:** Target concurrency sustained without stream degradation.

### Task T.8 (ENG-137) – Human listening panel

- **Implementation Details:** Weekly panel of 10 listeners rating naturalness, repetitiveness, annoyance; track over time; human review of first weeks for Indic languages (Plan §16).
- **Dependencies:** ENG-049.
- **Acceptance Criteria:** Weekly scores recorded; naturalness ≥ 4/5 target tracked.

### Task T.9 (ENG-138) – Red-team adversarial suite

- **Implementation Details:** Prompt injection via requests, offensive dedications, PII bait.
- **Dependencies:** ENG-050, ENG-051, ENG-071.
- **Acceptance Criteria:** Maintained suite; zero unsafe items reach air.

---

## Deployment / Release (Plan §11)

### Task D.1 (ENG-140) – Docker Compose MVP (single VM)

- **Implementation Details:**
  ```yaml
  services:
    postgres:   { image: postgres:16, volumes: ["pgdata:/var/lib/postgresql/data"] }
    redis:      { image: redis:7 }
    icecast:    { image: moul/icecast, ports: ["8000:8000"] }
    liquidsoap: { image: savonet/liquidsoap:v2.3.0, volumes: ["./station.liq:/station.liq", "media:/data"],
                  command: ["/station.liq"] }
    orchestrator: { build: ./orchestrator, depends_on: [postgres, redis, liquidsoap],
                    volumes: ["media:/data"], env_file: .env }
    api:        { build: ./api, ports: ["8080:8080"] }
    web:        { build: ./web, ports: ["80:80"] }
    prometheus: { image: prom/prometheus }
    grafana:    { image: grafana/grafana }
  volumes: { pgdata: {}, media: {} }
  ```
  - Pin the Liquidsoap image to the version the script is tested against (see ENG-002).
- **Dependencies:** ENG-002, ENG-003, ENG-058, ENG-063.
- **Acceptance Criteria:** `docker compose up` starts all nine services healthy; stream reachable on port 8000, API on 8080, web on 80.

### Task D.2 (ENG-141) – VM provisioning

- **Implementation Details:** Cloud-TTS design: 4 vCPU / 8 GB RAM / 100+ GB SSD (no GPU). Self-hosted TTS/ASR: add 1 × GPU (24 GB class) node (ENG-104).
- **Dependencies:** ENG-140.
- **Acceptance Criteria:** VM provisioned to spec; stack runs within resource limits.

### Task D.3 (ENG-142) – Kubernetes deployment

- **Implementation Details:** Migrate Docker Compose -> Kubernetes (Plan §2.1 Deployment); apply production hardening from ENG-096 – ENG-101.
- **Dependencies:** ENG-140, ENG-096.
- **Acceptance Criteria:** Station runs on a live cluster with probes, shared storage and restricted internal ports.

### Task D.4 (ENG-143) – Operational documentation

- **Implementation Details:** `docs/` contains persona bible, runbooks, licences (Plan §17).
- **Dependencies:** ENG-010, ENG-110.
- **Acceptance Criteria:** Runbooks exist for safe mode, failover, restore and on-call alerts.

---

## Final End-to-End Validation

### Task F.1 (ENG-150) – Success metrics validation

- **Implementation Details:** Measure dead-air minutes/week (target 0), average listening time, listener-rated naturalness (≥ 4/5), moderation-fail-after-air (0) (Plan §18 step 6).
- **Dependencies:** ENG-015, ENG-063, ENG-074, ENG-137.
- **Acceptance Criteria:** All targets met over a full week of operation.

### Task F.2 (ENG-151) – Phase exit sign-off and risk review

- **Implementation Details:** Confirm each phase exit criterion (ENG-016, ENG-049, ENG-068, ENG-076, ENG-089, ENG-106) and each risk mitigation in the table below.
- **Dependencies:** ENG-016, ENG-049, ENG-068, ENG-076, ENG-089, ENG-106.
- **Acceptance Criteria:** Signed-off checklist covering all phases and risks.

#### Risk -> mitigation traceability (Plan §16)

| Risk | Impact | Mitigation | Tasks |
|---|---|---|---|
| Music licensing not secured | Takedown / legal | Start licensing in Phase 0; fall back to royalty-free catalog | ENG-012, ENG-110 |
| Robotic/repetitive RJ | Listener churn | Bake-off, prosody variation, anti-repetition, weekly listening panel | ENG-013, ENG-033, ENG-030, ENG-137 |
| Hallucinated facts | Credibility loss | Grounded context only, `used_facts` verification, template fallback | ENG-025, ENG-053, ENG-028 |
| Offensive output / prompt injection | Reputation, legal | Untrusted-input handling, moderation both sides, delay + dump button | ENG-050, ENG-051, ENG-085 |
| Vendor outage / price change | Downtime, cost | Engine abstraction + secondary provider, cached segments | ENG-026, ENG-031, ENG-105 |
| Dead air | Immediate audience loss | Look-ahead buffer, safe playlist, silence probe, HA playout | ENG-041, ENG-038, ENG-065, ENG-097 |
| Voice/persona rights disputes | Legal | Original synthetic voice or documented consent | ENG-112 |
| Cost blow-out (bandwidth/TTS) | Margin | CDN, lower bitrate, caching, usage dashboards | ENG-091, ENG-090, ENG-105 |
| Indic-language quality gaps | Poor UX | Language-specific bake-off, pronunciation lexicon, human review of first weeks | ENG-013, ENG-032, ENG-137 |

---

## Appendix A – Cost Reference (Plan §14, order of magnitude — verify current pricing)

Assumptions: 24×7, RJ talks ~15–20% of airtime (~4–5 h/day), ~260k characters/day of speech (~7–8M chars/month).

| Item | Estimate / month | Notes |
|---|---|---|
| Cloud TTS (standard neural) | ~USD 100–150 | Premium expressive voices can be 5–10× higher |
| LLM script generation | ~USD 10–60 | ~2–3k segments/day × ~300 tokens; depends on model tier |
| ASR (voice notes/call-in) | ~USD 20–200 | Usage-driven |
| Compute (VM/K8s, no GPU) | ~USD 60–200 | Single 4 vCPU node -> small cluster |
| GPU (only if self-hosting) | ~USD 300–1,200 | 1 × 24 GB GPU, on-demand vs reserved |
| Bandwidth / CDN | ~USD 0.02–0.08 per GB | 1,000 avg listeners ≈ 40 TB/month at 128 kbps; HE-AAC 64 kbps halves it |
| Music licensing | Varies widely | Often the largest cost |
| Monitoring/Sentry, misc | ~USD 30–100 | |

## Appendix B – Plan Coverage Matrix

| Plan section | Covered by |
|---|---|
| §1 What we are building / goals / pre-render principle | Project Overview, ENG-041 |
| §2 / §2.1 Architecture and tech | Project Overview, ENG-002, ENG-003, ENG-047, ENG-095 |
| §3.1 Persona Bible | ENG-010 |
| §3.2 Station clock | ENG-022, ENG-023 |
| §3.3 Segment types | ENG-035, ENG-036, ENG-037, ENG-055, ENG-056, ENG-057, ENG-072, ENG-077 (long-form show segment) |
| §4 Data model + analysis pipeline | ENG-020, ENG-021 |
| §5.1 Grounded generation | ENG-025, ENG-026, ENG-027, ENG-028 |
| §5.2 LLM choice, anti-repetition | ENG-014, ENG-030, ENG-104 |
| §5.3 Guardrails | ENG-050 – ENG-054, ENG-042 |
| §6 TTS | ENG-013, ENG-031 – ENG-034 |
| §7.1 Talk-over mixing | ENG-029, ENG-035 |
| §7.2 Liquidsoap | ENG-038, ENG-040, ENG-066, ENG-093 |
| §7.3 Streaming and delivery | ENG-039, ENG-090, ENG-091 |
| §8 Orchestrator loop, selection, failures | ENG-041, ENG-045, ENG-047, ENG-023, ENG-024, ENG-123 |
| §9.1 Async interaction | ENG-070 – ENG-073 |
| §9.2 Live call-in | ENG-080 – ENG-089 |
| §10 Frontend and admin | ENG-043, ENG-058 – ENG-062, ENG-074, ENG-092, ENG-094 |
| §11 Infrastructure, hardening, monitoring | ENG-063 – ENG-067, ENG-096 – ENG-101, ENG-140 – ENG-142 |
| §12 Legal and ethics | ENG-110 – ENG-114, ENG-075 |
| §13 Testing | ENG-130 – ENG-138 |
| §14 Cost | ENG-105, Appendix A |
| §15 Roadmap | Phase sections and exit tasks |
| §16 Risks | ENG-151 traceability table |
| §17 Repository layout | ENG-001 |
| §18 Immediate next steps | ENG-011, ENG-012, ENG-013, ENG-038/039/044, ENG-048, ENG-015 |
