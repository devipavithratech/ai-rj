# Arffy AI-RJ — Project Analysis

| | |
|---|---|
| **Analysis date** | 2026-10-12 |
| **Commit analysed** | `e30acb2` (branch `main`, in sync with `origin/main`) |
| **Audience** | New developers and technical leads joining the project |
| **Method** | Read-only source inspection plus one execution of the test suite (see [§14](#14-analysis-scope-and-verification-log)). No application code, data or configuration was changed. |

**Path shorthand.** `ARS/` = `ai-rj-poc-implementation-assets/architecture/station-orchestrator-poc/ai_rj_station/`, which holds almost all runnable code. Line numbers refer to commit `e30acb2`.

**Evidence labels**
- **Verified**: confirmed by reading the code or running a command.
- **Unverified**: inferred from code but not executed.
- **Doc claim**: stated in project documentation and not independently checked.

> ⚠️ **Read [§9.1](#91-critical-findings) first.** API keys that look real are committed to a tracked file and have been pushed to the GitLab remote.

---

## Table of contents

1. [Executive summary](#1-executive-summary)
2. [Project overview and technology stack](#2-project-overview-and-technology-stack)
3. [System architecture](#3-system-architecture)
4. [Module and functionality inventory](#4-module-and-functionality-inventory)
5. [Business logic and end-to-end workflows](#5-business-logic-and-end-to-end-workflows)
6. [Data models and database](#6-data-models-and-database)
7. [API endpoint reference](#7-api-endpoint-reference)
8. [Configuration, API keys and environment variables](#8-configuration-api-keys-and-environment-variables)
9. [Security findings](#9-security-findings)
10. [External integrations](#10-external-integrations)
11. [Setup, execution and deployment guide](#11-setup-execution-and-deployment-guide)
12. [Testing and quality](#12-testing-and-quality)
13. [Implementation gaps, open questions and next steps](#13-implementation-gaps-open-questions-and-next-steps)
14. [Analysis scope and verification log](#14-analysis-scope-and-verification-log)

---

## 1. Executive summary

**What it is.** Arffy AI-RJ is an autonomous 24×7 internet radio station hosted by an AI radio jockey (RJ). It does the following on its own:
- picks music according to rotation rules and a format clock;
- writes short, grounded spoken links with an LLM, then checks them against safety guardrails;
- voices the links with TTS, ducks the music under the voice and normalises loudness;
- keeps about 10 minutes of finished audio queued in Liquidsoap, which streams through Icecast (MP3, AAC and HLS).

Listeners use a React PWA. Operators and moderators use an admin console backed by a FastAPI service.

**Who it is for.** The first named client is *Mukil Mathi FM*, a Tamil-speaking FM audience whose human RJ would be replaced for one-hour programmes (`docs/tasks/client_fm_integration_task.md`, `ARS/docs/decisions/ADR-0001-language-station-audience.md`). Three user groups exist:
- **Listeners**: web/PWA player, song requests, dedications and voice notes.
- **Station staff**: producers, moderators and operators working in the admin console.
- **Platform operators**: deployment, monitoring and on-call.

**Maturity.** This is an advanced proof of concept rather than a production system.

What works:
- The core broadcast loop, guardrails, admin API and player are implemented and tested.
- 400 tests pass and 9 are skipped (verified on 2026-10-12).
- The authors report a full Docker Compose stack run with live failure drills on 2026-10-08 (*doc claim*, `ARS/docs/reports/live_stack_verification_2026-10-08.md`).

What has never been run end to end:
- Kubernetes deployment.
- The Google ADK multi-agent path with a live model.
- The real-time call-in subsystem (LiveKit/SIP).
- Multi-station support.

The internal tracker (`docs/tasks/progress.md`) lists **78 of 120 tasks Completed and 42 Partially Implemented**.

**Top risks (details in §9 and §13):**
1. **Committed, pushed credentials.** `ARS/.env.example` (tracked) contains values in the format of a real Anthropic API key and a Google API key. They have been on `origin/main` since commit `81c8f2f`. Rotate both and scrub history.
2. **Insecure-by-default deployment.** Compose falls back to well-known placeholder passwords and tokens (`ADMIN_TOKEN`, Icecast admin, Postgres and others) and starts without warning. `kubectl apply -k k8s/` applies the *example* Secret.
3. **Configuration drift.** Compose has no `env_file:`. About 60 variables documented in `.env.example` never reach any container, including security controls such as `CORS_ORIGINS`, `TURNSTILE_*` and `TRUST_PROXY_HEADERS`. The bash CLI also loads `configs/local.env`, which can blank the LLM keys.
4. **Admin token exfiltration path.** The admin console honours a `?api=` URL parameter, so a crafted link sends the bearer token to any origin.
5. **Correctness defects in the playout release loop.** These include possible duplicate pushes after a partial failure and requests left stuck in `scheduled` (§5.2).
6. **No CI test gate.** `.gitlab-ci.yml` only includes Auto DevOps and SAST. Nothing in CI runs the 409-test suite or builds the web app.

---

## 2. Project overview and technology stack

### 2.1 Business domain and objectives

From `docs/tasks/engineering_task.md` and the ADRs:
- **Design principle: "Pre-render, don't real-time."** Every broadcast item is rendered ahead of air time. Only live listener calls need low latency.
- **Goals:**
  - zero dead air;
  - a consistent persona;
  - only grounded facts (the RJ may only state facts present in the track's sidecar data);
  - listener interaction;
  - web and mobile players;
  - an admin console.
- **Non-goals for v1:** voice cloning without consent, music generation, FM transmission.
- **Success metrics** (`ARS/docs/decisions/success-metrics.md`, draft):
  - dead air 0 min/week;
  - naturalness ≥ 4.0/5;
  - guardrail first-pass rate ≥ 90 %;
  - template fallback ≤ 5 %;
  - < 1 % of content rejected after air.
- **Phases** (`engineering_task.md:101-110`):

| Phase | Duration | Exit criterion |
|---|---|---|
| 0 Discovery | 1 week | Engines chosen, demo clip approved |
| 1 MVP | 3–4 weeks | 24 h unattended run |
| 2 Quality and safety | 3 weeks | 72 h soak and red-team |
| 3 Interaction | 3–4 weeks | Daily dedications, < 1 % rejected after air |
| 4 Live | 4–6 weeks | < 2 s voice-to-voice latency |
| 5 Scale | Ongoing | 5,000 listeners |

### 2.2 Technology stack

| Layer | Technology (version per manifests) | Evidence |
|---|---|---|
| Orchestrator | Python 3.12 image (3.10 locally); asyncio; SQLAlchemy 2 Core; PyYAML; numpy; ffmpeg | `ARS/orchestrator/Dockerfile`, `requirements.txt` |
| Script writing (LLM) | Anthropic Claude (`anthropic` SDK; default model `claude-opus-5-5`); Ollama (local); deterministic templates; Google ADK + Gemini (`google-adk>=2.10`, `mcp>=2.2`, optional) | `ARS/orchestrator/llm/factory.py`, `rj_poc.py:381-409` |
| TTS | Microsoft Edge TTS (`edge-tts`), Azure Speech REST, ElevenLabs, Piper (ONNX), espeak-ng | `ARS/orchestrator/tts/*` |
| Audio | ffmpeg filter graphs (sidechain compression, loudnorm), numpy gain envelopes | `ARS/orchestrator/rj_poc.py`, `audio/*` |
| Playout | Liquidsoap 2.2.4 (`savonet/liquidsoap:v2.2.4`) | `ARS/liquidsoap/station.liq` |
| Streaming | Icecast 2.4 (Debian 12 image); HLS from Liquidsoap; optional nginx CDN cache | `ARS/icecast/`, `ARS/ops/cdn/nginx.conf` |
| API | FastAPI ≥ 0.110, uvicorn, python-multipart; optional Redis | `ARS/api/requirements.txt` |
| Database | SQLite (default) or PostgreSQL 16 + optional pgvector; Alembic migrations | `ARS/orchestrator/models/` |
| Queue / cache | Redis 7 (optional): pub/sub, rate limits, Arq render queue | `ARS/api/api_state.py`, `ARS/orchestrator/worker.py` |
| Object storage | Local filesystem, or S3/MinIO via boto3 | `ARS/orchestrator/storage.py` |
| Frontend | React 19, Vite 6, hls.js, @sentry/browser; plain JSX, multi-page (player + admin) | `ARS/web/package.json` |
| Edge | nginx 1.27 (rate limits, CSP, body limits); optional OWASP ModSecurity CRS 4.25 WAF overlay | `ARS/web/nginx.conf`, `ARS/ops/compose/docker-compose.waf.yml` |
| Observability | Prometheus 2.54, Alertmanager 0.27, Grafana 11.2, Loki/Promtail 3.1, Blackbox exporter, Pushgateway, Sentry | `ARS/ops/*` |
| Secrets | `*_FILE` convention, Docker secrets overlay, HashiCorp Vault (KV v2; AppRole/K8s auth) | `ARS/orchestrator/paths.py`, `vault_secrets.py` |
| Deployment | Docker Compose (primary), Kubernetes manifests + kustomize (never applied to a cluster), cloud-init VM provisioning | `ARS/docker-compose.yml`, `ARS/k8s/` |
| Real-time (Phase 4, scaffolding) | LiveKit Agents, Asterisk SIP, faster-whisper / Deepgram ASR, streaming Anthropic/Ollama, streaming Edge TTS | `ARS/realtime/` |
| CI | GitLab Auto DevOps template + SAST only | `.gitlab-ci.yml` |

### 2.3 Repository structure

```text
arffy-ai-rj/
├── airj, airj.ps1, airj.cmd        Unified CLI (bash / PowerShell / cmd trampoline)
├── configs/local.env.example       CLI-level overrides (loaded by bash airj only)
├── scripts/                        CLI helper lib, service/port registry, .run/ PID+logs
├── templates/agentic-project/      Domain-neutral ADK project skeleton (1 smoke test)
├── docs/                           Plans, guides, task tracker, ADR copies, presentations
│   ├── architecture/  developer-guide/  user-guide/  plan/  tasks/  technologies/  skills/
│   └── project-analysis.md         ← this document
└── ai-rj-poc-implementation-assets/architecture/
    ├── single-song-ducking-poc/    Original single-song POC (rj_poc.py, sample mp3)
    └── station-orchestrator-poc/ai_rj_station/   ← "ARS", the actual product
        ├── orchestrator/   Broadcast engine (station loop, selector, clock, LLM, TTS, audio,
        │                   guardrails, playout client, DB models, storage, ADK agents)
        ├── api/            FastAPI service (public, listener, admin, metrics, internal hook)
        ├── web/            React player (index.html) + admin console (admin.html), nginx.conf
        ├── realtime/       Live call-in pipeline (Phase 4 scaffolding, test-only)
        ├── liquidsoap/     station.liq playout script
        ├── icecast/        Icecast image, config template, entrypoint
        ├── content/        YAML: station, programs, personas, clocks, voices, sponsors,
        │                   guardrail lists, topics, trivia, news sources, consent, lexicon
        ├── data/music/     Demo library sidecars (*.json; the audio is generated)
        ├── k8s/            Kubernetes manifests (00–16) + kustomization
        ├── ops/            Prometheus, Alertmanager, Grafana, Loki, blackbox, CDN, WAF,
        │                   Vault, compose overlays, config checker, probe
        ├── scripts/        backup.sh, restore.sh, run_local.sh, provision_vm.sh, asset makers
        ├── tools/          soak, load test, LLM eval, TTS bake-off, tone score, ASR bench,
        │                   listening panel, distribution, demo clip
        ├── tests/          21 test modules (409 tests) + red-team YAML
        └── docs/           ADRs/policies, runbooks, soak/latency/live reports
```

### 2.4 Entry points and startup

| Process | Entry point | Notes |
|---|---|---|
| Orchestrator | `ARS/orchestrator/station.py:1562`: `asyncio.run(amain())` | Docker `CMD ["python","station.py"]` with working directory `orchestrator/`. Imports are flat (`import rj_poc`), so it must run from that directory. There are no CLI arguments; all config comes from environment variables (`Config.from_env`, `station.py:121-141`). |
| API | `ARS/api/app.py:460`: `app = create_app()` | `uvicorn app:app --host 0.0.0.0 --port 8080 --proxy-headers --forwarded-allow-ips "*"` (`ARS/api/Dockerfile:28`). |
| Render worker (optional) | `ARS/orchestrator/worker.py:201` (`python worker.py`) | Only used when `RENDER_MODE=queue` (Arq + Redis). |
| Playout | `ARS/liquidsoap/station.liq` | Telnet control on port 1234. |
| Icecast | `ARS/icecast/entrypoint.sh` renders `icecast.xml.tmpl` with envsubst. | |
| Web | Vite dev server on :3000, or the nginx image (`ARS/ops/web/Dockerfile`). | |
| Original POC | `python orchestrator/rj_poc.py demo\|run\|selftest` | Self-contained single-song demo. |

**Orchestrator startup sequence** (`create_station`, `station.py:1479-1536`):
1. Create the data directories.
2. Scan the music library (sidecar JSON).
3. Open the Store (SQLite or Postgres). This runs `create_all` and, on Postgres, an Alembic auto-migrate under an advisory lock.
4. Load and validate `ContentRegistry`.
5. Build the selector (`RuleSelector`), the LLM writer, the TTS router and the guardrail `Guard` (seeded from the last 50 segments).
6. Build the news and trivia sources and the format clock.
7. Build the request sources (DB plus legacy `requests.jsonl`).
8. Build the Liquidsoap `Playout` client, then enter `Station.run()`.

---

## 3. System architecture

### 3.1 Architectural style

This is a **modular monolith plus playout sidecars**. Two Python processes (orchestrator and API) share one database and one `DATA_DIR` volume. They **do not call each other over the network.**
- **API → orchestrator** coordination goes through:
  - flag files (`DATA_DIR/SAFE_MODE`, `DATA_DIR/MUTE_RJ`);
  - a command drop-box (`DATA_DIR/commands/<ms>_<cmd>.json`);
  - shared DB rows.
- **Orchestrator → API** coordination goes through `DATA_DIR/status.json`, a heartbeat that the API reads.
- **Liquidsoap → API**: an HTTP `POST /internal/now-playing` on every track change.
- **API → Liquidsoap**: telnet directly, for the emergency, dump, rearm and status commands.

### 3.2 Architecture diagram

```mermaid
flowchart LR
  subgraph Listeners
    P[React PWA player<br/>index.html]
    TG[Telegram bot]
  end
  subgraph Staff
    A[Admin console<br/>admin.html]
  end
  subgraph Edge
    N[nginx web edge<br/>rate limits, CSP]
    W[(optional WAF / CDN)]
  end
  subgraph Core
    API[FastAPI api :8080]
    ORC[Orchestrator<br/>station.py]
    WK[Render worker<br/>optional, Arq]
  end
  subgraph Playout
    LS[Liquidsoap :1234 telnet<br/>:8005 harbor]
    LSS[Liquidsoap standby<br/>optional]
    IC[Icecast :8000<br/>live.mp3 / live.aac]
    HLS[(HLS volume)]
  end
  subgraph State
    DB[(SQLite or Postgres 16<br/>+ pgvector)]
    R[(Redis<br/>optional)]
    FS[(DATA_DIR volume<br/>music, rendered, flags,<br/>commands, status.json)]
    S3[(S3 / MinIO<br/>optional)]
    CT[(content/ YAML)]
  end
  subgraph External
    LLM[Anthropic / Ollama /<br/>Gemini via ADK]
    TTS[Edge / Azure / ElevenLabs /<br/>Piper / espeak]
    WX[Open-Meteo, RSS news,<br/>MusicBrainz, Cover Art Archive]
    CF[Cloudflare Turnstile]
  end
  P --> N --> API
  A --> N
  P -->|audio| N --> IC
  N --> HLS
  TG --> N
  API <--> DB
  API <--> R
  API -->|flags, commands| FS
  API -->|telnet: emergency/dump/rearm| LS
  API --> CF
  ORC <--> DB
  ORC <--> FS
  ORC --> CT
  API --> CT
  ORC -->|telnet push / queue / on_air| LS
  ORC --> LLM
  ORC --> TTS
  ORC --> WX
  ORC -.->|RENDER_MODE=queue| R -.-> WK
  ORC -.-> S3
  LS -->|POST /internal/now-playing| API
  LS --> IC
  LS --> HLS
  LSS -.-> IC
```

### 3.3 Authentication, authorisation and sessions

| Surface | Mechanism | Evidence |
|---|---|---|
| Admin API (`/api/admin/*`) | **One shared static bearer token** (`ADMIN_TOKEN`), compared in constant time. No users, roles, sessions, expiry or login endpoint. Returns 503 if the token is unset and 401 on a mismatch. | `ARS/api/admin_routes.py:36-46`, `api_state.py:113-114` |
| Audit identity | Client-supplied `X-Actor` header, sanitised to 40 characters and recorded as `admin:<actor>`. **Self-asserted, not authenticated.** | `admin_routes.py:45` |
| Admin console session | The token and actor name are kept in `sessionStorage` (`airj_token`, `airj_actor`). Sign-in calls `GET /api/admin/status`. Sign-out only clears storage. | `ARS/web/src/admin/AdminApp.jsx:17-21,63-75` |
| Listener endpoints | Anonymous. Protected by per-IP rate limit, honeypot field, optional Cloudflare Turnstile CAPTCHA (`REQUIRE_CAPTCHA`, default off) and nginx limits. | `ARS/api/app.py:370-410` |
| Internal hook | `X-Internal-Token` = `INTERNAL_TOKEN`. If unset, the hook accepts any request that has no `X-Forwarded-For` header. | `app.py:433-442` |
| Telegram webhook | `X-Telegram-Bot-Api-Secret-Token` = `TELEGRAM_WEBHOOK_SECRET`. Returns 404 when unset. | `app.py:412-418` |
| Metrics, SSE, WebSocket | Unauthenticated in the app. nginx returns 404 for `/metrics` externally. | `app.py:310-346,446`, `web/nginx.conf:62-64` |
| Liquidsoap telnet | **No authentication**, binds 0.0.0.0:1234. Isolation relies on network placement. | `station.liq:37-39` |

There is **no role-based access control**. Every token holder has full admin rights, including the privacy purge, content edits, the emergency controls and library uploads.

### 3.4 Background processing, scheduling, queues and caching

| Component | Where | Behaviour |
|---|---|---|
| Station main loop | `station.py:1437-1467` | Ticks every `POLL_S` (3 s). Ticks again immediately after a successful fill. Backs off 1→30 s if Liquidsoap is unreachable. |
| Janitor | `station.py:1355+` | Every 600 s: prunes rendered files, the TTS cache (14 days / 500 MB) and the S3 object cache (LRU). |
| Library rescan | `station.py` (`maybe_rescan`) | Every 300 s (hard-coded). |
| API analytics loop | `api/app.py:93-124` | Polls Icecast `status-json.xsl` every `ANALYTICS_INTERVAL_S` (60) and writes to `analytics_samples`. |
| API purge loop | `api/app.py:137-145` | Waits 60 s after start, then runs `purge_listener_data(PURGE_LISTENER_DATA_DAYS=30)` every `PURGE_INTERVAL_S` (86,400). |
| Voice-note ASR | `api/api_intake.py:150-190` | FastAPI `BackgroundTask` (in-process) when `VOICE_NOTE_ASR` is set. |
| Library upload analysis | `admin_routes.py:582-620` | In-process background task. Job status lives in process memory (`_upload_jobs`), so it is lost on restart. |
| Render queue | `orchestrator/worker.py` | Optional Arq queue `airj:render` on Redis. Falls back to inline rendering on error. |
| Redis | `api_state.py:126-238` | Now-playing pub/sub `airj:now_playing` and key `airj:now_playing:current`; fixed-window rate limit keys `airj:rl:*`. **Not used as a data cache.** |
| Caches | TTS (`DATA_DIR/cache/tts`), normalised music (`cache/*.flac`), S3 read-through (`objcache/`), cover art (`art/`) | All file-based. |
| Cron jobs | Compose `backup` service (02:00 UTC loop), `probe` service (every 60 s); k8s CronJobs `09-probe` (every 5 min) and `14-backup` (02:00) | |

### 3.5 Module dependency overview

- `station.py` sits at the centre of the orchestrator. It imports: `rj_poc`, `library`, `selector/*`, `clock/*`, `programs/registry`, `context/*`, `llm/*`, `tts/*`, `audio/*`, `segments/*`, `guardrails/*`, `playout`, `models/store`, `storage`, `worker`, `weather`, `call_stats` and `error_tracking`.
- `api/` imports orchestrator modules directly through `PYTHONPATH=/app/orchestrator`. Those modules are `models.store`, `guardrails`, `playout`, `programs.registry`, `clock`, `library`, `ingest`, `storage`, `paths` and `realtime.asr` (voice notes only). **The orchestrator and API images therefore share code but deploy separately.**
- `adk/` depends on `agentic_framework/` (a domain-neutral layer); `adk/core/*` are re-export shims. The MCP servers run as stdio subprocesses and import `library` and `weather`.
- `realtime/` imports `guardrails`, `tts.router` and `models.store`. No production module imports `realtime/`, except the optional voice-note ASR in the API.

---

## 4. Module and functionality inventory

Status key:
- **Complete**: implemented and tested, used in the main path.
- **Partial**: works, but with known gaps.
- **Unwired**: implemented but not connected to the running product.
- **Scaffold**: test-only or never run.
- **Missing**: no implementation.

| # | Module | Purpose and features | Who uses it | Key files | Status | Evidence and limitations |
|---|---|---|---|---|---|---|
| M1 | Station loop and look-ahead buffer | Keeps about 600 s of audio queued. Fills slot by slot; adopts the queue after a restart; handles safe and mute modes, held slots awaiting approval, command processing and `status.json` heartbeat. | System | `orchestrator/station.py`, `playout/__init__.py` | **Complete** (with defects) | `tests/test_station.py` (23), `test_station_programs.py` (24); 1 h render soak passed (doc claim). Defects in §5.2. |
| M2 | Format clocks and schedule | YAML clocks (`default_hour`, `morning_drive`, `night`, `talk_hour`), a daypart schedule, conditional slots and hard-timed news at :00/:30. | Producer (edits through the admin clock editor) | `orchestrator/clock/format_clock.py`, `content/clocks/*.yaml` | **Complete** | `test_clock_selector.py` (36). `Program.clock` is unused; the schedule alone picks the clock. |
| M3 | Music selection | Rule selector: song gap 4 h / 3 items, artist gap 1 h / 1 item, licence/explicit/active gates, category, energy curve, BPM flow, weighted top-5, relaxation ladder. | System | `orchestrator/selector/rules.py`, `library.py` | **Complete**; similarity is **Unwired** | Similarity (`like=`) is never passed by the station, so pgvector embeddings do not affect selection. |
| M4 | Context building | Time, daypart, air-time clock, weather (Open-Meteo), RSS news (disabled by default), trivia, dedication, persona, programme, allowed facts, must-mention. | System | `orchestrator/context/*`, `weather.py` | **Complete** | `test_content_llm.py` (18). Weather and DB calls block the event loop. |
| M5 | Script writing (LLM) | Anthropic structured output, Ollama, template writers; retry ×3 with guardrail feedback; template fallback. | System | `orchestrator/rj_poc.py`, `llm/*` | **Complete** for template and Ollama. Anthropic is **Partial** (live calls not verified by the analysts) | Uses `client.beta.messages.create(..., betas=["server-side-fallback-2026-07-01"])`; whether these parameters are accepted is unverified. Prompt regression with a real LLM is skipped by default. |
| M6 | ADK multi-agent writer (`LLM=adk`) | Gemini agents (`dj_agent`, `break_agent`, `moderation_agent`) with MCP tools (music, listener, weather, playout) and a TF-IDF "RAG" index. | System (opt-in) | `orchestrator/adk/**`, `agentic_framework/**` | **Partial / experimental** | 15 wiring tests; live Gemini call never run (`adk/README.md:130`). Persona prompt is not passed. Listener MCP uses weaker moderation. `station_supervisor` agent is **Unwired**. |
| M7 | Guardrails | Normalisation (homoglyph, leet, zero-width), PII and injection sanitising, EN/HI/TA blocklists and allowlist, politics, invented numbers and entities, fact grounding, heuristic moderation, repetition and catchphrase cooldown, escalation with webhook. | System, moderators | `orchestrator/guardrails/*`, `content/guardrails/*` | **Complete** (heuristic). Anthropic moderator **Unwired** | `test_guardrails.py` (31), `test_redteam.py` (81 YAML cases). The station hard-codes `make_moderator("heuristic")` (`station.py:162`), so `RJ_MODERATION` has no effect on segments. Template fallback output is not re-checked. |
| M8 | TTS routing | Per-voice profiles, cost tiers, failover chain, consent gate for custom voices, SSML (Azure), lexicon, prosody jitter, cache. | System | `orchestrator/tts/*`, `content/voices.yaml` | **Complete** (Edge and espeak exercised); Azure, ElevenLabs and Piper **Unverified** live | `test_tts_audio.py` (29). |
| M9 | Audio production and QA | Voice FX chain, ducking (sidechain), bed mixes, loudness to −16 LUFS, back-announce over the outro, show assembly, QA gate (duration, loudness, true peak, clipping, dead air, duck depth). | System | `rj_poc.py`, `segments/*`, `audio/*` | **Complete** | QA failure twice gives a `failed` segment and a fallback. Song breakdowns of more than 2 s in a link file may trip the dead-air check (unverified). |
| M10 | Programmes, personas, sponsors | Programme schedule, approval-required programmes, persona YAML with versions and A/B split, paid and house sponsor reads with an hourly cap, produced promos. | Producer | `orchestrator/programs/registry.py`, `content/*.yaml`, `api/admin_personas.py` | **Complete** with gaps | The sponsor counter is in memory. The show `sponsor` block is LLM-generated, which contradicts the "never rewritten" rule in `sponsors.yaml`. `banned_phrases` is not enforced in code. |
| M11 | Listener requests and dedications | Text, voice-note and Telegram intake; sanitising, escalation, moderation; moderator approval; re-screening at air time; consent recording. | Listener, moderator | `api/app.py`, `api/api_intake.py`, `orchestrator/library.py` | **Complete** (text). Voice **Partial** (ASR optional; faster-whisper not installed by default). Telegram **Complete** (code) but env vars not wired in Compose. | Requests can get stuck in `scheduled` (§5.2). A legacy `requests.jsonl` path coexists and bypasses DB moderation. |
| M12 | Admin console and API | Live controls, script review, request moderation, escalations, YAML content editor with validation and backups, persona versions and A/B, library upload, clock editor, analytics, audit log, privacy purge. | Operators, producers, moderators (single shared token) | `api/admin_routes.py`, `admin_personas.py`, `web/src/admin/**` | **Complete** (no RBAC) | `test_api.py` (54), `test_persona_versions.py` (6). No frontend tests. |
| M13 | Listener player (PWA) | HLS with MP3 fallback, SSE now-playing with poll fallback, history, album art, Media Session, share, request form, voice recorder, AI disclosure, anonymous listen beacons, service worker. | Listener | `web/src/player/**`, `web/public/*` | **Complete** | No automated tests. The authors' "20/20 headless Chrome checks" have no committed script. |
| M14 | Playout and streaming | Liquidsoap queues `radio`/`urgent`, safe playlist fallback, blank detection, emergency rotation, live harbor with 7 s delay and dump, client feed, loudness hardening, MP3/AAC/HLS outputs, standby failover. | System, operators | `liquidsoap/station.liq`, `icecast/*` | **Complete** (live drill: doc claim) | No crossfades by design. HE-AAC not verified. |
| M15 | Data and storage | Store (14 tables), Alembic, pgvector, S3/MinIO publishing, backups and PITR restore. | System | `orchestrator/models/*`, `storage.py`, `scripts/backup.sh`, `restore.sh` | **Complete** (SQLite); Postgres **Complete** (5 tests skipped unless a database is supplied) | §6. |
| M16 | Observability | `/metrics` (derived from `status.json` and the DB), Prometheus rules (21 alerts), Grafana dashboard, Loki, Blackbox, stream probe, Sentry. | Platform ops | `api/api_metrics.py`, `ops/*` | **Partial** | Orchestrator exports no metrics endpoint of its own. Grafana and Loki not verified (doc claim). No `promtool` rule tests. Nothing in the repo writes `probe.json` (which `api_metrics` reads). |
| M17 | Secrets management | `paths.secret()`: Vault → `NAME_FILE` → env; Docker secrets overlay; Vault dev overlay. | Platform ops | `orchestrator/paths.py`, `vault_secrets.py`, `ops/vault/*` | **Partial** | The script writer reads `ANTHROPIC_API_KEY` from env directly (`rj_poc.py:518`), bypassing Vault and `_FILE`. Vault is not wired in k8s. |
| M18 | Real-time call-in | Streaming ASR → LLM → sentence chunker → TTS; consent flow; broadcast delay and dump; barge-in; latency budget; LiveKit agent; SIP templates. | Listener caller (future) | `realtime/**` | **Scaffold** | 47 tests with fakes. LiveKit, SIP and Deepgram never run. The delay line has no feed into Liquidsoap. Ollama 1B fails the latency budget (p95 6.7 s, doc claim). |
| M19 | Distribution | PLS, M3U and XSPF playlists; radio-browser submission tool; Icecast YP. | Platform ops | `api/api_distribution.py`, `tools/distribution.py` | **Complete** (code) | `test_distribution.py` (14). |
| M20 | Mobile app | Native app. | Listener | `mobile/README.md` | **Missing** | README only; the PWA stands in. |
| M21 | Multi-station / multi-tenant | — | — | — | **Missing** | No tenant or station column anywhere. |
| M22 | Ops tooling | Soak, load test, LLM eval, TTS bake-off, tone scoring, ASR bench, listening panel, demo clip. | Engineers | `tools/*` | **Complete** (tools); several real runs pending | `test_tools.py` (20). `asr_bench.py` is untested and has not been run. |

---

## 5. Business logic and end-to-end workflows

### 5.1 Core rules and constants

| Rule | Value | Source |
|---|---|---|
| Target look-ahead buffer | 600 s (`TARGET_BUFFER_S`) | `station.py:94-111` |
| Low-buffer threshold (unapproved slot loses its voice) | 60 s (`MIN_BUFFER_S`) | same |
| Review horizon when slots await approval | 1800 s (`REVIEW_HORIZON_S`) | same |
| Song separation | 240 min **and** 3 items | `station.py:1495` (overrides `SelectorConfig` defaults, which are the reverse) |
| Artist separation | 60 min **and** 1 item | same |
| Relaxation order | category → intro → language quota → artist gap ×0.5/×0.25/0 → song gap ×0.5/×0.25/0 → item gaps | `selector/rules.py:40-45` |
| Protected rules (never relaxed unless nothing would pass) | track active, licence not expired, licence present if `require_licence`, explicit tracks only at night | `rules.py:205-212` |
| Talk-over eligibility | `intro_ms ≥ 4000` | `library.py:19`, `rules.py:28` |
| Link word budget | `max(6, int((intro_s − 0.9) × 2.6))` | `rj_poc.py` (`word_budget`) |
| Script attempts | 3, with rejection reasons fed back; a `politics:` problem stops at once; then template fallback | `rj_poc.py:495-514` |
| Loudness | Music −17, voice −15, **final −16 LUFS**; Liquidsoap hardening −15 LUFS, ceiling −1.5 dBFS | `rj_poc.py:48-57`, `station.liq:180-191` |
| QA gate | −16 ± 1.5 LUFS, true peak ≤ −0.5 dBTP, 0 clipped samples, dead air ≤ 2 s, voice-over-bed ≥ 10 dB, bed duck ≥ 6 dB | `audio/qa.py` |
| Spoken length rules | back_announce 5–10 s, weather_time 20–40, dedication 15–30, news 45–90, station_id 3–8 | `segments/spoken.py:35-36` |
| News | Exactly at :00 and :30 (±5 s, fill up to 420 s beforehand); 3–5 headlines required | `station.py:677-697`, `context/news.py` |
| Back-announce over the outro | `outro_ms ≥ 2500` | `segments/back_announce.py` |
| Repetition | Jaccard of word 3-grams ≥ 0.6 against the last 50 lines; catchphrase cooldown 120 min / 8 items | `guardrails/repetition.py`, `content/guardrails/catchphrases.yaml` |
| Moderation flag threshold | 0.5 | `guardrails/moderation.py:19` |
| Listener text limits | Name 40, message 280, song 120 characters (after sanitising) | `api/api_intake.py:85-97` |
| Request rate limit | `REQUESTS_PER_HOUR` = 5 per IP (and nginx 6/min) | `api_state.py`, `web/nginx.conf:18` |
| Sponsor reads | Paid reads under `max_per_hour`, least played first, spoken "Sponsored by …" label, logged as `ad` | `station.py:786-827` |
| Data retention | Listener data purged after 30 days | `admin_routes.py:887-903`, `store.py:814` |

**Kill switches**
- `DATA_DIR/SAFE_MODE`: music only, with no LLM or TTS calls. Queued RJ items are removed through `airj.remove`.
- `DATA_DIR/MUTE_RJ`: no RJ voice. Jingles and produced promos still air.
- Liquidsoap `airj.safe_mode`: an independent mode that skips the `radio` queue. **The orchestrator never uses it.**

### 5.2 Workflow A: produce and air the next segment (autonomous)

**Trigger:** each `tick()` (`station.py:1253-1281`) where buffered + held seconds fall below the target.

```mermaid
sequenceDiagram
  autonumber
  participant T as Station.tick
  participant C as FormatClock
  participant S as RuleSelector
  participant X as Context builder
  participant L as LLM writer
  participant G as Guard (guardrails)
  participant V as TTS router
  participant M as Mixer + QA
  participant D as Store (DB)
  participant P as Playout (telnet)
  participant Q as Liquidsoap
  T->>P: refresh() — radio.queue / request.on_air
  T->>T: process_commands, reload content, enforce SAFE/MUTE
  T->>C: next_slot(air_at = now + buffered + held)
  C-->>T: slot kind (plain/link/break/spoken/show/jingle/news/fill)
  T->>S: pick(need_intro, air_at, category)
  S-->>T: track (record in history)
  T->>X: build ctx (time, weather, news, trivia, dedication, facts)
  loop up to 3 attempts
    T->>L: generate(ctx, max_words, feedback)
    L-->>T: {text, emotion, used_facts}
    T->>G: check_script(text, ctx)
    G-->>T: problems[] (empty = pass)
  end
  alt still failing
    T->>T: StationTemplateLLM fallback (not re-checked)
  end
  T->>V: synthesize(text, voice profile, tier)
  V-->>T: wav (failover edge → piper → espeak …)
  T->>M: voice FX → duck/bed mix → −16 LUFS → QA
  alt QA fails twice
    M-->>T: QAFailed → segment 'failed' → plain song
  end
  T->>D: create_segment(status approved | pending_review), log_moderation
  T->>T: hold slot until approved (if programme requires)
  T->>P: push annotate:title,artist,rj_kind:/data/rendered/x.flac
  P->>Q: radio.push … → rid
  T->>D: schedule log, segment → queued
  Q-->>T: on_air (next refresh) → segment aired, play_log
```

**Decision points and failure handling** (`station.py`):

| Failure | Behaviour |
|---|---|
| Guardrail rejects 3 attempts | Template line. A politics hit skips straight to the template. |
| LLM exception | Counted as a problem, then the retry or template path. |
| TTS failure on a link or break | Generic pre-recorded clip from `DATA_DIR/fallback/` plus the song (`station.py:772-782`). This clip airs **without QA or normalisation**. |
| TTS failure on a spoken segment | Segment skipped (a station_id becomes a jingle); the song airs. |
| QA fails twice | `failed` segment row, `qa_failures` incremented, plain song. |
| Unapproved held slot and buffer < 60 s | Segment set to `expired`. **Only `plain` items survive**, so a link slot, whose song is baked into the voice file, loses its music too. |
| Liquidsoap unreachable | Exponential backoff from 1 s to 30 s. The heartbeat keeps `status.json` fresh, so liveness passes and readiness fails. |
| Orchestrator dies | Liquidsoap plays out its queue, then the `data/safe` playlist (no dead air). |
| Item vanishes from the queue without airing | Logged as undecodable; segment set to `expired`. |
| Liquidsoap restarted (queue lost) | `lost_total` incremented; segments expired; on the next start, `adopt()` rebuilds pending items from Liquidsoap metadata. |

**Defects found by reading the code** (unverified at runtime):
1. **Duplicate pushes after a partial failure.** In `_release` (`station.py:1112-1142`), each item of a slot is pushed in a loop, and the slot is removed from `pending` only after the loop finishes. `_push` calls `self.store.log` directly (`station.py:1168`), not through the error-swallowing `_db` wrapper. If the second push or the DB log raises, the slot stays at the head of `pending`, and the next tick pushes every item again, including the ones already queued.
2. **Requests stranded in `scheduled`.** When a slot is expired or rejected, removed by safe or mute mode, or lost from Liquidsoap, its listener request is never moved back to `approved` or to a terminal state.
3. **Event-loop blocking.** `_next_slot` calls `weather.get()` (urllib, 5 s timeout) and a DB query on the asyncio thread (`station.py:661`). `write_status()` runs a selector dry-run on that thread too.
4. **Template fallback skips guardrails.** Template and extension lines also contain station catchphrases that are on cooldown ("you're listening to", "stay tuned").
5. **Typos fall through silently.**
   - `LLM` set to an unknown value becomes the template writer (`rj_poc.py:517-527`).
   - On the legacy TTS path, any `TTS` value other than `edge` or `auto` (e.g. `azure` without a registry) goes straight to espeak (`rj_poc.py:574-588`).
6. **Edited scripts re-rendered unevenly.** `_rerender_edited` ignores edited `link` scripts, and re-voices `show` and `break` items as a bed-less promo (`station.py:1093-1110`).
7. **Hard dependency on `anthropic`.** `from anthropic import Anthropic` sits at module top level (`rj_poc.py:45`), so the package is required even for template or Ollama runs.

### 5.3 Workflow B: listener request → moderation → on air

```mermaid
sequenceDiagram
  autonumber
  participant U as Listener (RequestForm.jsx)
  participant N as nginx
  participant A as API POST /api/requests
  participant I as api_intake
  participant D as DB
  participant Mo as Moderator (RequestsTab.jsx)
  participant O as Orchestrator
  U->>N: POST /api/requests {name,message,song,consent,captcha,website}
  N->>A: (6 req/min/IP limit, 64 KB body)
  A->>A: honeypot? → fake 201, store nothing
  A->>A: per-IP rate limit (5/h) → 429
  A->>A: Turnstile verify (if configured / required) → 400/503
  A->>I: create_request()
  I->>I: sanitise (strip PII, injection, markup; truncate)
  I->>D: INSERT listener_requests (pending)
  I->>D: INSERT consent_records (if consent)
  I->>I: detect_sensitive(raw) → escalation?
  I->>D: INSERT escalations (open) + status escalated
  I->>I: heuristic moderation + blocklist
  I->>D: INSERT moderation_events
  A-->>U: 201 {id, status: pending|escalated}
  Mo->>A: GET /api/admin/requests
  Mo->>A: POST /api/admin/requests/{id}/approve
  A->>D: 409 if open escalation or empty; else status approved (+audit)
  O->>D: next_approved_request() (FOR UPDATE SKIP LOCKED) → scheduled
  O->>O: re-screen at air time → rejected if it now fails
  O->>O: dedication slot / link / listener_corner block uses it
  O->>D: on air → aired
```

**Validation and failure responses**
- 422: the message and song are both empty, or nothing remains after sanitising (the row is still stored, as `rejected`).
- 429 with `Retry-After`: rate limit exceeded.
- 400: CAPTCHA failed.
- 503: CAPTCHA is required but not configured.
- Self-harm or abuse text is escalated and **cannot be approved** until the escalation is resolved.

**Voice notes** (`POST /api/requests/voice`) follow the same path. On top of that:
- The content type must be `audio/*`, the file must be ≤ `VOICE_NOTE_MAX_BYTES` (2 MiB) and at least 512 bytes.
- The file is saved to `DATA_DIR/voice_notes/`.
- Optional faster-whisper transcription runs in a background task.
- Approval returns 409 until a transcript or message exists.

**Telegram** (`POST /api/requests/telegram`) also follows the same path, with channel `telegram`, rate-limited per chat.

### 5.4 Workflow C: producer script review (approval-required programmes)

Programmes with `approval: required` (e.g. `talk_hour`) create segments in status `pending_review`, and the station holds the slot for up to `REVIEW_HORIZON_S`. In the Script review tab (`ScriptsTab.jsx`), the producer can:
- **Approve** (`POST …/segments/{id}/approve`) → `approved` → pushed on the next release.
- **Reject** → `rejected` → only the music airs.
- **Edit** (`POST …/edit`, allowed in draft, pending_review or approved) → `info.needs_render`, re-voiced before the push.
- **Regenerate with feedback** (`POST …/regenerate`, from pending_review only) → `draft` + `info.regenerate`, re-written by the station → `pending_review` again. Shows cannot be regenerated.

If the buffer drops below 60 s while a slot waits, the slot expires and goes out as music only, so dead air never waits on a human.

### 5.5 Workflow D: content and persona editing

1. `GET /api/admin/content` lists the YAML files and runs registry validation.
2. The editor loads a file (`GET /content/file`) and validates it (`POST /content/validate`). Validation copies the whole `CONTENT_DIR` into a temp directory, applies the edit and re-runs the registry, clock and blocklist checks. Only *new* problems count as errors.
3. Save (`PUT /content/file`):
   - Runs validation again; returns 422 if it fails.
   - Backs up the old file to `DATA_DIR/content_history/`.
   - Writes atomically.
   - Writes the audit entry `content.save`.
   - Drops a `reload_content` command.
4. On its next tick the orchestrator runs `registry.reload_if_changed()`.

Persona versions (`POST /personas/{pid}/versions`) and programme A/B selection (`PUT /programs/{id}/persona`) are layered on the same save path. A/B assignment is a deterministic sha256 bucket per programme and time; each segment records its `persona_version` for the A/B stats.

### 5.6 Workflow E: operator live controls

| Action | API | Mechanism | Effect |
|---|---|---|---|
| Safe mode | `POST /api/admin/safe-mode` | `SAFE_MODE` flag file | Music only; queued RJ items removed |
| Mute RJ | `POST /api/admin/mute-rj` | `MUTE_RJ` flag file | No voice; jingles and promos kept |
| Skip | `POST /api/admin/skip` | Command file | Orchestrator sends `radio.skip` |
| Urgent announcement | `POST /api/admin/urgent` | DB segment (status `approved`, no review) | Rendered and pushed to the `urgent` queue |
| Emergency | `POST /api/admin/emergency` | **Telnet** `airj.emergency on/off` | Jingle and safe rotation; 502 if Liquidsoap is unreachable |
| Dump / re-arm | `POST /api/admin/dump`, `/rearm` | **Telnet** | Drops the delayed live harbor audio |
| Reload content | `POST /api/admin/reload-content` | Command file | Registry reload |

All of these actions are audited. Note that in Kubernetes the NetworkPolicy allows only the orchestrator to reach Liquidsoap port 1234 (`k8s/07-networkpolicy.yaml:23-25`), so **emergency, dump, rearm and the playout status will fail from the API pod** (§9).

### 5.7 Workflow F: library upload

1. `POST /api/admin/library/upload` (multipart, ≤ `LIBRARY_UPLOAD_MAX_MB` = 200; nginx 210 MB).
2. The filename is sanitised and the extension checked against `.wav .mp3 .flac .ogg .m4a`. The file is streamed to `MUSIC_DIR/uploads/*.part` and renamed atomically. A sidecar JSON is written.
3. `upsert_track` runs with `active = has licence OR allow_unlicensed`.
4. A background task runs `ingest_file` (loudness, BPM, energy, intro and outro analysis; optional S3 upload) and extracts embedded cover art.

**The station reads the sidecar JSON, not the `tracks` table**, when choosing music. `tracks.active` therefore does not gate playout. The licence gate uses the sidecar's `licence` field, and `require_licence` defaults to false. Admin uploads also do not create similarity embeddings; only `ingest.py --db` does.

### 5.8 Workflow G: now-playing propagation

1. Liquidsoap `on_metadata` runs on each track change and sends `POST /internal/now-playing` with `X-Internal-Token`.
2. `NowPlayingHub.update()` de-duplicates on rid + title and fans the update out to SSE and WebSocket queues (max 20 per subscriber; dropped when full). It also publishes to Redis `airj:now_playing` for other API replicas.
3. The player's `EventSource` on `/api/now-playing/stream` receives the update. If SSE fails, the player polls `/api/now-playing` every 10 s for 60 s, then retries SSE.
4. `/ws/nowplaying` exists but **no client uses it**, and it was never verified live.

### 5.9 Lifecycle state machines

**Segments** (`orchestrator/models/store.py:29-39`):

```mermaid
stateDiagram-v2
  [*] --> draft
  [*] --> pending_review
  [*] --> approved
  draft --> pending_review
  draft --> approved
  pending_review --> approved
  pending_review --> draft : regenerate / send back
  approved --> rendered
  approved --> queued
  rendered --> queued
  queued --> aired
  draft --> rejected
  pending_review --> rejected
  approved --> expired
  queued --> expired : lost / safe-mode removal
  approved --> failed : QA failed twice
  aired --> [*]
```

In addition, any non-terminal status can move to `rejected`, `failed` or `expired`. The terminal statuses are `aired`, `rejected`, `failed` and `expired`.

**Listener requests** (`store.py:41-48`):
- pending → approved | escalated
- escalated → approved (only after the escalation is resolved; enforced by the API)
- approved → scheduled
- scheduled → aired | approved (put back)
- any non-terminal status → rejected | failed | expired

Status changes use an optimistic `WHERE status = current` guard and raise "changed concurrently" if the row moved.

**Escalations:** open → resolved.

**Consent (realtime):** IDLE → AWAITING → GRANTED or DENIED. Maximum 2 attempts; fails closed.

---

## 6. Data models and database

### 6.1 Engine and schema management

- **Schema style:** SQLAlchemy **Core** `Table` definitions (`orchestrator/models/db.py`). There are no ORM classes or relationship objects.
- **Engine:** SQLite by default (`DATA_DIR/station.db`). PostgreSQL 16 is used when `DATABASE_URL` is set; it is resolved through Vault, then `DATABASE_URL_FILE`, then env (`paths.py:20-31`).
- **Portable types** (`db.py:26-79`):
  - `JsonText`: TEXT on SQLite, JSONB on Postgres.
  - `TextList`: comma-joined TEXT on SQLite, `TEXT[]` with a GIN index on Postgres.
- **Schema creation:** `Store.__init__` always calls `metadata.create_all()`. On Postgres, when `DB_AUTO_MIGRATE≠0`, it also runs Alembic `upgrade head` under `pg_advisory_lock` and stamps databases that were created by `create_all` (`store.py:168-201`).
- **Migrations** (`orchestrator/models/migrations/versions/`):
  - `0001_initial`: 11 tables.
  - `0002_pg_types_embeddings_sessions`: JSONB and TEXT[] conversion on Postgres, plus `track_embeddings`, `listen_sessions` and an optional pgvector `embedding vector(36)` column with an HNSW index.
  - `tests/test_models.py:424-445` asserts that the migrations match the metadata.
- **Concurrency:** each Store method runs in its own transaction, serialised by a per-process `RLock`. The orchestrator's `_db()` wrapper logs and swallows DB errors, so a DB outage never stops audio but silently drops audit and segment rows.
- **Conventions:** no tenant or station column (single station). No soft-delete columns (`tracks.active` is an enable flag). Timestamps are naive station-local datetimes. All defaults are Python-side; there are no server defaults.

### 6.2 Tables

| Table | Purpose | Key columns (types; constraints) | Lifecycle / notes |
|---|---|---|---|
| `schedule` | Legacy log of items pushed to playout. Used for queue adoption after a restart and as a history fallback. | `scheduled_at`, `air_at` (ISO **TEXT**), `kind`, `track_path`, `title`, `artist`, `duration_s` FLOAT, `file`, `script`, `info` (TEXT JSON). All nullable; no indexes. | Timestamps are inconsistent (TEXT here, DATETIME everywhere else). |
| `tracks` | Music catalogue | `path` TEXT **UNIQUE NOT NULL**; `title`, `artist` NOT NULL; `album`, `year`, `language`(16), `genre` TextList (GIN on Postgres), `mood`(32), `bpm`, `energy`, `valence`, `popularity`, `lufs`; `explicit` BOOL default false; `duration_ms`, `intro_ms`, `outro_ms`; `mbid`(36); `license_ref`, `license_expires`(ISO date); `facts_json`, `tags_json`, `extra_json`; `active` BOOL default true; `created_at`, `updated_at` | `active=false` when there is no licence. **Not read by playout** (sidecars are). |
| `segments` | Every generated spoken item, with its full LLM context and review status | `kind`(32) NOT NULL; `program`(64); `status`(16) NOT NULL, indexed; `script_text` NOT NULL; `ssml`; `context_json` NOT NULL; `info_json`; `moderation_json`; `audio_path`; `duration_s`; `air_at`; `llm_model`, `tts_voice`(64); timestamps | State machine in §5.9. |
| `play_log` | What actually aired | `rid`(64) idx; `kind` NOT NULL; `title`, `artist`, `track_path`; `track_id` → tracks (SET NULL); `segment_id` → segments (SET NULL); `aired_at` NOT NULL idx; `ended_at`; `duration_ms` | An open play has `ended_at IS NULL`. |
| `listener_requests` | Dedications and song requests (personal data) | `channel`(16) NOT NULL (web/voice/telegram); `display_name`, `message`, `song_query`, `contact`, `audio_path`; `track_id` → tracks (SET NULL, **never written**); `status`(16) idx; `moderation_json`; `created_at` idx; `updated_at` | Purged after 30 days. `audio_path` and edits are written outside Store, with no audit (`api_intake.update_request_fields`). |
| `moderation_events` | Every moderation verdict | `target_type`(16) + `target_id`(64), composite index; `flagged` BOOL; `categories_json`; `provider`; `text` (**raw, up to 1000 chars**); `created_at` | Polymorphic soft reference (no FK). The latest verdict is copied into `*.moderation_json`. |
| `escalations` | Human-review queue for sensitive content | `category`(32); `text` (raw); `source` (request/live_call); `ref_id`; `status` open/resolved idx; `created_at`, `resolved_at`, `resolved_by`, `note` | |
| `analytics_samples` | Icecast listener counts | `at` idx; `mount` (`all` = total); `listeners` | |
| `audit_log` | Append-only audit trail | `at` idx; `actor`; `action`(64); `details_json` | Never purged. |
| `consent_records` | Voice-rights and listener consent | `subject` (voice id or `request:<id>`); `scope`; `document_ref`; `granted_by`; `granted_at`; `expires` | Validity is computed at read time. No index on `subject`. |
| `usage_events` | Metered usage (LLM tokens, TTS chars, bandwidth) | `at` idx; `kind`; `provider`; `units`; `cost_usd` | **`cost_usd` is always 0.0**: no caller passes a cost, so `airj_usage_cost_usd_24h` is always 0. |
| `track_embeddings` | Similarity vectors | `track_id` PK → tracks (CASCADE); `model` (`meta-v1`); `dim` (36); `vector_json`; `updated_at`; plus `embedding vector(36)` + HNSW (Postgres with pgvector only, created by migration) | Written only by `ingest.py --db`. Effectively unused by selection (§4 M3). |
| `listen_sessions` | Anonymous player sessions | `session_id`(64) UNIQUE; `client_type`; `ua_family`; `started_at` idx; `last_event_at`; `ended_at`; `playing_since`; `seconds_listened`; `skip_count`; `pause_count` | Not covered by the retention purge, although `.env.example:89` implies it is. |
| `alembic_version` | Migration bookkeeping | | |

### 6.3 Entity relationships

```mermaid
erDiagram
  TRACKS ||--o| TRACK_EMBEDDINGS : "track_id (CASCADE)"
  TRACKS ||--o{ PLAY_LOG : "track_id (SET NULL)"
  SEGMENTS ||--o{ PLAY_LOG : "segment_id (SET NULL)"
  TRACKS ||--o{ LISTENER_REQUESTS : "track_id (never populated)"
  LISTENER_REQUESTS ||--o{ MODERATION_EVENTS : "soft: target_type=request"
  SEGMENTS ||--o{ MODERATION_EVENTS : "soft: target_type=segment"
  LISTENER_REQUESTS ||--o{ ESCALATIONS : "soft: source=request, ref_id"
  LISTENER_REQUESTS ||--o{ CONSENT_RECORDS : "soft: subject=request:<id>"
  AUDIT_LOG }o--|| ANY_ENTITY : "soft: details_json"
```

Standalone tables: `analytics_samples`, `usage_events`, `listen_sessions`, `schedule`.

Data held **outside the DB**:
- Personas, programmes, voices, clocks, sponsors and guardrail lists: YAML in `CONTENT_DIR`, versioned through file backups in `DATA_DIR/content_history`.
- Track metadata used by playout: sidecar JSON next to each audio file.

**Integrity notes**
- SQLite never sets `PRAGMA foreign_keys=ON`, so `ON DELETE` rules are not enforced there.
- Track metadata exists in two places (sidecar JSON and `tracks`). Listener requests have two sources too (DB and legacy `requests.jsonl`). Recent history also has two sources (`play_log`, with `schedule` as fallback).

### 6.4 File-based runtime state (`DATA_DIR`, default `/data`)

| Path | Writer → reader | Purpose |
|---|---|---|
| `status.json` | Orchestrator (atomic) → API, `healthcheck.py`, MCP playout server | Heartbeat, buffer, queue, rundown and counters |
| `commands/<ms>_<cmd>.json` | API → orchestrator (consumed and deleted) | `skip`, `reload_content` |
| `SAFE_MODE`, `MUTE_RJ` | API → orchestrator | Kill-switch flags |
| `requests.jsonl` | MCP listener server / legacy | Legacy request queue (bypasses DB moderation) |
| `music/*.json`, `music/uploads/` | Ingest and admin upload → station | Library sidecars (the source of truth for playout) |
| `rendered/` | Renderer → Liquidsoap | Finished segments |
| `cache/tts/`, `cache/*.flac`, `objcache/`, `art/` | Various | Caches |
| `voice_notes/`, `consent_audio/` | API, realtime | Personal audio (purged) |
| `content_history/` | Admin content saves | Backups of YAML files |
| `safe/`, `jingles/`, `fallback/`, `promos/` | Asset scripts | Fallback audio |
| `probe.json` | **No writer in the repo** → `api_metrics.py` | Stream probe result |

### 6.5 Seed data, backup and restore

- **Demo library:** `orchestrator/seed_demo_library.py` synthesises 6 tracks (3 artists × 2) plus 2 safe fillers. It is used by `airj build` and by the k8s initContainer. The sidecars are committed in `ARS/data/music/*.json`.
- **Backup** (`ARS/scripts/backup.sh`; Compose `backup` profile `ops`; k8s CronJob 02:00) writes:
  - `pg_dump -Fc`, plus an optional `pg_basebackup` for point-in-time recovery (or a SQLite `.backup`);
  - `content.tar.gz` and `media.tar.gz`;
  - `SHA256SUMS`;
  - an optional copy to `BACKUP_S3_URI`.

  Retention is 14 days. Objects stored only in S3 media buckets are not included.
- **Restore** (`ARS/scripts/restore.sh`):
  - Usage: `restore.sh <dir> [--db] [--content] [--media] [--yes] [--target-time T | --pitr]`.
  - Verifies the checksums before restoring.
  - Point-in-time recovery requires Postgres to be stopped.
  - Runbook: `ARS/docs/runbooks/restore.md`.

---

## 7. API endpoint reference

**Service overview** (`ARS/api/`)
- FastAPI on port 8080. The admin routers use prefix `/api/admin` and router-level `Depends(require_admin)`.
- The only middleware is CORS: `CORS_ORIGINS`, default `*`, with credentials enabled only when the origin is not `*`.
- Security headers, body limits and edge rate limits come from nginx (`ARS/web/nginx.conf`), not from the app.
- A global exception handler returns `500 {"detail":"internal error"}` and reports the error to Sentry.
- **Total: 62 routes**, verified by enumerating decorators:
  - 15 HTTP routes plus 1 WebSocket in `app.py`;
  - 42 routes in `admin_routes.py`;
  - 4 routes in `admin_personas.py`.

**Common admin errors.** Every admin route can return:
- 503: `ADMIN_TOKEN` is not configured.
- 401: the bearer token is missing or wrong.
- 422: validation error.

**Frontend usage.** Every frontend API call maps to a backend route; no call points to a missing route. The *Caller* column lists the frontend file (path under `ARS/web/src/`).

### 7.1 Public, listener and internal routes (`api/app.py`)

| Method | Path | Auth | Request | Processing / DB | Success | Errors | Caller |
|---|---|---|---|---|---|---|---|
| GET | `/api/health` | none | — | Reads `status.json` age and the flag files | 200 `{ok, status_age_s, safe_mode, mute_rj}` | — | Docker/k8s health checks, tests |
| GET | `/api/station` | none | — | `station.yaml` + `distribution.directory()` | 200 `{name, frequency, disclosure_line, disclosure_page, streams{mp3,aac,hls}, requests{per_hour, captcha, captcha_required, captcha_sitekey, voice_notes, max_voice_bytes}, privacy{retention_days}, analytics{listen_events}, sentry, directory}` | — | `player/useStation.js:14`, `admin/AdminApp.jsx:59` |
| GET | `/listen.pls`, `/listen.m3u`, `/listen.xspf` | none | — | Playlist built from station.yaml and the stream URLs | 200 (scpls / mpegurl / xspf) | — | Directories, `tools/distribution.py` |
| GET | `/api/art/placeholder.svg` | none | query `seed`≤200, `kind`≤32 | Deterministic SVG | 200 | 422 | indirect (`player/NowPlaying.jsx`) |
| GET | `/api/art/{track_id}` | none | path `track_id:int` | Cache → file next to audio → Cover Art Archive redirect → ffmpeg extract → placeholder; reads `tracks` | 200 file / 302 / SVG | 404 | `player/NowPlaying.jsx` |
| POST | `/api/listen/events` | none (per-IP limit) | raw JSON ≤ 4096 B: `{session_id (8–64, [A-Za-z0-9_-]), event (start/play/resume/heartbeat/pause/skip/stop), client_type?}` or `{events:[1..10]}` | Upsert into `listen_sessions` | 204 | 404 (disabled), 413, 422, 429 | `player/useListenBeacons.js:21` |
| GET | `/api/now-playing` | none | — | Hub current + history (falls back to `status.json` + `play_log`) | 200 `{current{title,artist,rj_kind,rid,at,rj_talking,track_id,art}, history[], source}` | — | `player/useNowPlaying.js:80` |
| GET | `/api/now-playing/stream` | none | query `max_events` | SSE; keep-alive every 15 s | 200 `text/event-stream` | — | `player/useNowPlaying.js:90` |
| WS | `/ws/nowplaying` | none | — | Pushes `{current}` on change, `{ping}` every 25 s | — | — | **tests only** |
| POST | `/api/requests` | none (rate limit, optional CAPTCHA, honeypot) | JSON `{name≤80, message≤600, song?≤200, website?(honeypot), consent:bool, captcha?≤4096}` | Workflow B (§5.3); writes `listener_requests`, `consent_records`, `escalations`, `moderation_events` | 201 `{ok, id, status}` | 400, 422, 429, 503 | `player/RequestForm.jsx:71` |
| POST | `/api/requests/voice` | as above | multipart `audio` (required, `audio/*`, 512 B – 2 MiB), `name`, `song`, `website`, `consent`, `captcha` | Saves the file to `voice_notes/`, creates the request, optional ASR in the background | 201 `{ok, id, status, transcribing}` | 400, 413, 415, 422, 429, 503 | `player/VoiceRecorder.jsx:87` |
| POST | `/api/requests/telegram` | `X-Telegram-Bot-Api-Secret-Token` | Telegram `update` object (untyped `dict`) | Reads the message text; ignores `/commands`; rate limit per chat | 200 `{ok, id, status}` or `{ok, ignored}` | 401, 404 (unconfigured) | Telegram |
| POST | `/internal/now-playing` | `X-Internal-Token` (see §9) | `{title≤500, artist≤500, rj_kind/kind≤32, rid}` | Hub update → SSE/WS fan-out + Redis publish | 200 `{ok, current}` | 401, 403 | Liquidsoap `station.liq:194-214` |
| GET | `/metrics` | none (blocked at nginx) | — | Prometheus text built from `status.json`, the hub and DB aggregates | 200 | `airj_store_up 0` on DB error | Prometheus |

### 7.2 Admin: live controls and review (`api/admin_routes.py`)

| Method | Path | Request | Processing | Success | Errors | Caller |
|---|---|---|---|---|---|---|
| GET | `/api/admin/status` | — | `status.json` + counts + listeners + pending commands | 200 | — | `AdminApp.jsx:63`, `LiveTab.jsx:18` |
| POST | `/api/admin/safe-mode` | `{on:bool}` | SAFE_MODE flag + audit | `{safe_mode}` | — | `LiveTab.jsx:40` |
| POST | `/api/admin/mute-rj` | `{on:bool}` | MUTE_RJ flag + audit | `{mute_rj}` | — | `LiveTab.jsx:45` |
| POST | `/api/admin/skip` | — | Command file + audit | `{command}` | — | `LiveTab.jsx:66` |
| POST | `/api/admin/reload-content` | — | Command file + audit | `{command}` | — | `LiveTab.jsx:67` |
| POST | `/api/admin/urgent` | `{text: 3–600}` | Sanitise; create segment `urgent` with status `approved`; audit | `{id, status}` | — | `LiveTab.jsx:72` |
| POST | `/api/admin/emergency` | `{on?}` | Telnet `airj.emergency` + audit | `{emergency, liquidsoap}` | 502 | `LiveTab.jsx:51` |
| POST | `/api/admin/dump` / `/rearm` | — | Telnet + audit | `{dumped, liquidsoap}` | 502 | `LiveTab.jsx:57,63` |
| GET | `/api/admin/playout` | — | Telnet `airj.status` | `{reachable, …}` (always 200) | — | `LiveTab.jsx:17` |
| GET | `/api/admin/segments` | `status` (comma list), `limit` 1–500 | List segments (script omitted) | 200 | — | `ScriptsTab.jsx:68` |
| GET | `/api/admin/segments/{sid}` | — | One segment | 200 | 404 | tests only |
| POST | `/api/admin/segments/{sid}/approve` / `/reject` | `{note≤500}?` | `set_segment_status` + audit | segment | 404, 409 | `ScriptsTab.jsx:15,21` |
| POST | `/api/admin/segments/{sid}/edit` | `{script: 1–2000}` | Only in draft / pending_review / approved; sets `info.needs_render` | segment | 404, 409 | `ScriptsTab.jsx:32` |
| POST | `/api/admin/segments/{sid}/regenerate` | `{feedback: 1–500}` | Only from pending_review → draft + `info.regenerate` | segment | 404, 409 | `ScriptsTab.jsx:27` |
| GET | `/api/admin/segments/{sid}/audio` | — | File, only if inside DATA_DIR | audio | 404 | `ScriptsTab.jsx:48` |
| GET | `/api/admin/requests` | `status`, `limit` | Requests with escalations; contact masked | 200 | — | `RequestsTab.jsx:63` |
| POST | `/api/admin/requests/{rid}/approve` | `{note}?` | 409 if an escalation is open or the request is empty | request | 404, 409 | `RequestsTab.jsx:16` |
| POST | `/api/admin/requests/{rid}/reject` | `{note}?` | status `rejected` | request | 404, 409 | `RequestsTab.jsx:21` |
| PATCH | `/api/admin/requests/{rid}` | `{name?≤80, message?≤600, song?≤200}` | Only in pending / escalated / approved; re-screens voice requests | request | 404, 409 | `RequestsTab.jsx:26` |
| GET | `/api/admin/requests/{rid}/audio` | — | Voice note | audio | 404 | `RequestsTab.jsx:42` |
| GET | `/api/admin/escalations` | `all:bool` | List (includes raw text) | 200 | — | `EscalationsTab.jsx:13` |
| POST | `/api/admin/escalations/{eid}/resolve` | `{note}?` | `resolve_escalation` + audit | `{id, status}` | 404 | `EscalationsTab.jsx:19` |

### 7.3 Admin: content, library, analytics and privacy

| Method | Path | Request | Processing | Success | Errors | Caller |
|---|---|---|---|---|---|---|
| GET | `/api/admin/content` | — | List YAML + validation problems (returns the absolute server path) | 200 | — | `ContentTab.jsx:30` |
| GET | `/api/admin/content/file` | `path` | Path confined to CONTENT_DIR, `.yaml/.yml` only | `{path, content}` | 400, 404 | `ContentTab.jsx:34` |
| POST | `/api/admin/content/validate` | `path`; `{content≤500000}` | Validation in a temp copy | `{ok, errors, warnings}` | 400 | `ContentTab.jsx:41` |
| PUT | `/api/admin/content/file` | same | Validate → backup → atomic write → audit → reload command | `{saved, backup, command, warnings}` | 400, 422 | `ContentTab.jsx:46` |
| GET | `/api/admin/content/history` | `path?` | Up to 200 backups | 200 | — | `ContentTab.jsx:58` |
| GET | `/api/admin/content/history/{name}` | — | Basename only | `{name, content}` | 404 | `ContentTab.jsx:61` |
| GET | `/api/admin/library` | — | `tracks` table (or a music dir scan) + licence status | `{source, count, tracks}` | — | `LibraryTab.jsx:21` |
| POST | `/api/admin/library/upload` | multipart `file` + metadata (`title, artist, album, year 1800–2200, language, mood, genre, licence, licence_expires ISO, allow_unlicensed`) | Workflow F (§5.7) | 201 `{id, file, bytes, analysis_status, active, licence_status}` | 413, 415, 422 | `LibraryUpload.jsx:16` (XHR) |
| GET | `/api/admin/clocks` | — | Clock files, active clock, 12-slot preview, schema | 200 | — | `LibraryTab.jsx:21` |
| POST | `/api/admin/clocks/{name}/validate` | `name` `^[a-z0-9][a-z0-9_-]{0,63}$` (not `schedule`); `{name?, slots[1..200]}` | Build YAML → validate | `{ok, errors, warnings, path, yaml}` | 400 | `ClockEditor.jsx:100` |
| PUT | `/api/admin/clocks/{name}` | same | Content save path + audit `clock.save` | 200 | 400, 422 | `ClockEditor.jsx:104` |
| GET | `/api/admin/analytics` | `hours` (0, 2160] | Listeners, series, plays by kind, requests, usage, sessions | 200 | — | `AnalyticsTab.jsx:36` |
| GET | `/api/admin/usage` | `hours` | `usage_summary` | 200 | — | **no caller (orphan)** |
| GET | `/api/admin/audit` | `limit` 1–1000 | `audit_log` | 200 | — | `AuditTab.jsx:12` |
| GET | `/api/admin/consents` | — | All `consent_records` | 200 | — | **no caller (orphan)** |
| POST | `/api/admin/privacy/purge` | `{older_than_days?≥0}` | `purge_listener_data` + orphan voice files + audit | `{older_than_days, rows_deleted, orphan_files_deleted, last_purge}` | — | `AuditTab.jsx:18` |

### 7.4 Admin: personas (`api/admin_personas.py`)

| Method | Path | Request | Processing | Success | Errors | Caller |
|---|---|---|---|---|---|---|
| GET | `/api/admin/personas` | — | Personas, versions, programme selections | 200 | — | `PersonaVersions.jsx:74` |
| POST | `/api/admin/personas/{pid}/versions` | `{from_version?, version? ^[A-Za-z0-9][A-Za-z0-9_.-]{0,31}$, notes?≤300}` | Writes `personas/<pid>@<ver>.yaml` via the content save path | 201 | 400, 404, 409, 422 | `PersonaVersions.jsx:81` |
| PUT | `/api/admin/programs/{prog_id}/persona` | `{version?}` or `{ab:{ver:weight}}` (≥ 2 weights > 0; each 0–1000) | Rewrites `programs.yaml` keys, preserving comments | 200 | 404, 422 | `PersonaVersions.jsx:25` |
| GET | `/api/admin/personas/ab-stats` | `program?`, `limit` 1–5000 | Aggregates segments and play_log by persona version | `{rows, sampled}` | — | `PersonaVersions.jsx:74` |

### 7.5 Orphaned or unused endpoints

- `GET /api/admin/usage` and `GET /api/admin/consents` have no caller anywhere in web, tools, tests or the orchestrator.
- `WS /ws/nowplaying` and `GET /api/admin/segments/{sid}` are called by tests only.
- `ARS/api/README.md` is stale: it omits three modules and puts the WebSocket at the wrong path.

---

## 8. Configuration, API keys and environment variables

> No secret values appear in this section. "Placeholder default" means the repository ships a known, guessable fallback value.

### 8.1 How configuration is loaded

1. **The `paths.secret(NAME)` lookup chain** (`ARS/orchestrator/paths.py:20-31`) checks, in order:
   1. Vault KV v2, when `VAULT_ADDR` is set;
   2. the file at `NAME_FILE`;
   3. env `NAME`.

   It is used for `DATABASE_URL`, `ADMIN_TOKEN`, `INTERNAL_TOKEN`, the Azure, ElevenLabs and S3 keys, `SENTRY_DSN`, `RJ_ESCALATION_WEBHOOK` and the moderation `ANTHROPIC_API_KEY`. **The script writer is the exception:** it reads `os.environ["ANTHROPIC_API_KEY"]` directly (`rj_poc.py:518`).
2. **Docker Compose** substitutes `${VAR:-default}` from `ARS/.env` into explicit `environment:` blocks. **There is no `env_file:`**, so a variable reaches a container only if it is listed in that container's `environment:` block.
3. **The bash CLI** (`airj:90-96`) exports `configs/local.env`. Shell variables override `.env` during Compose substitution, so empty keys in `local.env` can blank the keys in `.env` (unverified at runtime; this is standard Compose precedence). `airj.ps1` does not load `local.env`, so the two CLIs behave differently.
4. **Kubernetes** uses ConfigMap `ai-rj-config` (`k8s/01-configmap.yaml`, 47 keys) and Secret `ai-rj-secrets` (`k8s/02-secret.example.yaml`, 13 keys). The ConfigMap is missing about 80 variables that `.env.example` documents.
5. **Liquidsoap and Icecast** implement their own `_FILE` lookup (`station.liq`, `icecast/entrypoint.sh`).

### 8.2 Credentials and external service configuration

| Service / purpose | Variable(s) | Consumed by | Required? | Notes |
|---|---|---|---|---|
| Anthropic Claude (script writer) | `ANTHROPIC_API_KEY`, `RJ_LLM_MODEL` (default `claude-opus-5-5`), `RJ_LLM_EFFORT` (`low`) | `orchestrator/rj_poc.py:389-390,518` | Required for `LLM=anthropic`; with `LLM=auto` and no key, the template writer is used | Env only (no Vault or `_FILE`). **A real-looking value is committed in `.env.example:10`.** |
| Anthropic (moderation, opt-in) | `ANTHROPIC_API_KEY`, `RJ_MODERATION`, `RJ_MODERATION_MODEL` | `guardrails/moderation.py:126-190` | Optional | Ignored for segments (hard-coded heuristic) |
| Anthropic (realtime) | `ANTHROPIC_API_KEY`, `RJ_REALTIME_MODEL` | `realtime/llm_stream.py` | Scaffold | |
| Google Gemini via ADK | `GOOGLE_API_KEY` (read by the SDK), `ADK_MODEL` (default `gemini-flash-latest`) | `orchestrator/adk/*`, `agentic_framework/settings.py` | Only for `LLM=adk` | **A real-looking value is committed in `.env.example:18`.** |
| Ollama | `OLLAMA_URL`, `OLLAMA_MODEL`, `RJ_REALTIME_OLLAMA_MODEL` | `llm/ollama.py`, `realtime/llm_stream.py` | Only for `LLM=ollama` | No authentication |
| Azure Speech | `AZURE_SPEECH_KEY`, `AZURE_SPEECH_REGION` | `tts/azure.py:24-25` | Optional TTS | Uses `secret()` |
| ElevenLabs | `ELEVENLABS_API_KEY`, `ELEVENLABS_VOICE_ID` | `tts/elevenlabs.py:24`, `realtime/livekit_agent.py` | Optional | Requires consent for custom voices |
| Piper | `PIPER_BIN`, `PIPER_MODEL`, `PIPER_MODEL_LICENSE` | `tts/piper.py:27-29` | Optional | Refuses non-commercial model licences |
| Deepgram | `DEEPGRAM_API_KEY` | `realtime/asr.py:293` | Scaffold | Not passed by Compose |
| LiveKit | `LIVEKIT_URL`, `LIVEKIT_API_KEY`, `LIVEKIT_API_SECRET` (read by the SDK) | `realtime/livekit_agent.py` | Scaffold | Not in `.env.example` |
| Cloudflare Turnstile | `TURNSTILE_SECRET`, `TURNSTILE_SITEKEY`, `REQUIRE_CAPTCHA`, `TURNSTILE_VERIFY_URL` | `api/api_state.py:96-98`, `api_intake.py:122-146` | Optional (off) | **None of these is passed by Compose or k8s.** `REQUIRE_CAPTCHA` is missing from `.env.example`. |
| Telegram | `TELEGRAM_WEBHOOK_SECRET` | `api/app.py:412-418` | Optional | Not passed by Compose or k8s. Callback: `POST {PUBLIC_URL}/api/requests/telegram`. |
| Admin API | `ADMIN_TOKEN` | `api_state.py:86`, `admin_routes.py:36` | Required for admin | **Placeholder default** in `docker-compose.yml:230` |
| Liquidsoap → API hook | `INTERNAL_TOKEN` | `api_state.py:86`, `station.liq:75` | Recommended | Placeholder default (`docker-compose.yml:29,102`) |
| Postgres | `POSTGRES_PASSWORD`, `DATABASE_URL` | postgres image; `models/db.py:296`, `backup.sh`, `restore.sh` | Required in Compose | Placeholder default (`docker-compose.yml:27,199,380`). The local `ARS/.env` does not set `POSTGRES_PASSWORD`, so the default is in use. |
| Icecast | `ICECAST_SOURCE_PASSWORD`, `ICECAST_ADMIN_PASSWORD`, `ICECAST_RELAY_PASSWORD` | `icecast/entrypoint.sh`, `station.liq:64` | Required | Placeholder defaults (`docker-compose.yml:62-64,93,516`; `entrypoint.sh:21-23`). Icecast `:8000` (including `/admin`) is published publicly. |
| Live harbor | `HARBOR_PASSWORD`, `CLIENT_HARBOR_PASSWORD` | `station.liq:78,82` | Required if harbor is on | Placeholder default (`docker-compose.yml:104`) |
| S3 / MinIO | `STORAGE_BACKEND`, `S3_ENDPOINT_URL`, `S3_REGION`, `S3_BUCKET*`, `S3_PREFIX`, `S3_ACCESS_KEY_ID`, `S3_SECRET_ACCESS_KEY`, `MINIO_ROOT_USER`, `MINIO_ROOT_PASSWORD` | `storage.py:273-285` | Optional | MinIO root password has a placeholder default (`docker-compose.yml:481,501`) |
| Sentry | `SENTRY_DSN`, `SENTRY_DSN_WEB`, `SENTRY_ENVIRONMENT`, `SENTRY_RELEASE`, `SENTRY_TRACES_SAMPLE_RATE`, `VITE_SENTRY_*` | `error_tracking.py`, `web/src/lib/sentry.js` | Optional | |
| Escalation webhook | `RJ_ESCALATION_WEBHOOK` | `guardrails/escalation.py:84` | Optional | 5 s timeout, no retry |
| Alerting | `ALERT_PAGERDUTY_ROUTING_KEY`, `ALERT_PAGERDUTY_URL`, `ALERT_ONCALL_WEBHOOK_URL`, `ALERT_TEAM_WEBHOOK_URL` | `ops/alertmanager/entrypoint.sh` | Optional | Missing from `.env.example` |
| Grafana | `GRAFANA_ADMIN_PASSWORD` | Compose → `GF_SECURITY_ADMIN_PASSWORD` | Required in Compose | Placeholder default (`docker-compose.yml:298`) |
| Vault | `VAULT_ADDR`, `VAULT_TOKEN`, `VAULT_ROLE_ID`, `VAULT_SECRET_ID`, `VAULT_NAMESPACE`, `VAULT_KV_MOUNT`, `VAULT_SECRET_PATH`, `VAULT_CACHE_TTL_S`, `VAULT_REQUIRED`, `VAULT_CACERT`, `VAULT_K8S_ROLE`, `VAULT_K8S_JWT_PATH`, `VAULT_DEV_ROOT_TOKEN` | `vault_secrets.py:70-173`, `ops/compose/docker-compose.vault.yml` | Optional | Dev root token has a placeholder default. Not wired in k8s. |

### 8.3 Main non-secret runtime settings

**Orchestrator** (`station.py:121-141`):

| Variable | Default |
|---|---|
| `DATA_DIR` | `/data` |
| `MUSIC_DIR` | `DATA_DIR/music` |
| `CONTENT_DIR` | `<ARS>/content` |
| `LS_HOST` | `liquidsoap` |
| `LS_PORT` | `1234` |
| `TARGET_BUFFER_S` | `600` |
| `MIN_BUFFER_S` | `60` |
| `POLL_S` | `3` |
| `CLOCK_SOURCE` | `auto` |
| `CLOCK_PATTERN` | `link,plain,break,plain,plain` |
| `SELECTOR` | `rules` |
| `LLM` | `auto` (`auto`, `anthropic`, `template`, `ollama` or `adk`) |
| `TTS` | `auto` |
| `TTS_VOICE` | `en-IN-NeerjaNeural` |
| `RJ_LANGUAGE` | `English` |
| `WEATHER_LAT`, `WEATHER_LON`, `WEATHER_TEXT` | empty |
| `SONG_GAP` | `3` |
| `ARTIST_GAP` | `1` |
| `KEEP_HOURS` | `2` |
| `REVIEW_HORIZON_S` | `1800` |
| `DISCLOSURE_EVERY_MIN` | `0` |
| `AUDIO_QA_GATE` | `1` |
| `TTS_CACHE` | `1` |
| `TTS_CACHE_DAYS` | `14` |
| `TTS_CACHE_MB` | `500` |
| `STORAGE_CACHE_MAX_MB` | `20000` |
| `DB_AUTO_MIGRATE` | `1` |
| `LOG_LEVEL` | `INFO` |

**Render worker**: `RENDER_MODE=inline|queue`, `REDIS_URL`, `RENDER_QUEUE`, `RENDER_TIMEOUT_S=180`, `RENDER_QUEUE_FALLBACK=true`, `RENDER_WORKER_JOBS=2`. An invalid `RENDER_MODE` crashes startup.

**API** (`api_state.py:57-110`):

| Variable | Default |
|---|---|
| `CORS_ORIGINS` | `*` |
| `TRUST_PROXY_HEADERS` | `1` |
| `REQUESTS_PER_HOUR` | `5` |
| `VOICE_NOTE_MAX_BYTES` | 2 MiB |
| `VOICE_NOTE_ASR` | (unset) |
| `LISTEN_EVENTS_PER_MIN` | `30` |
| `LIBRARY_UPLOAD_MAX_MB` | `200` |
| `PURGE_LISTENER_DATA_DAYS` | `30` |
| `PURGE_INTERVAL_S` | `86400` |
| `ANALYTICS_POLL`, `ANALYTICS_INTERVAL_S` | `1`, `60` |
| `ICECAST_STATUS_URL` | (Icecast status URL) |
| `PUBLIC_URL`, `STREAM_MP3_URL`, `STREAM_AAC_URL`, `STREAM_HLS_URL`, `STREAM_KBPS_DEFAULT` | (stream URLs) |
| `LS_TIMEOUT_S` | `3` |

**Liquidsoap** (`station.liq:59-82`): `PLAYOUT_ROLE`, `ICECAST_HOST`, `ICECAST_PORT`, `SAFE_DIR`, `EMERGENCY_DIR`, `BLANK_MAX_S=5`, `BLANK_THRESHOLD_DB=-45`, `MP3_MOUNT`, `AAC_MOUNT`, `AAC_ENABLED`, `HLS_DIR`, `AUDIO_HARDENING`, `LOUDNESS_TARGET_LUFS=-15`, `NOW_PLAYING_URL`, `HARBOR_ENABLED`, `HARBOR_PORT=8005`, `BROADCAST_DELAY_S=7`, `CLIENT_FEED_URL`, `CLIENT_HARBOR_ENABLED`.

**Web** (`vite.config.js`, `lib/api.js`): `AIRJ_API_URL`, `AIRJ_ICECAST_URL`, `AIRJ_WEB_PORT=3000`, `VITE_API_URL`; nginx uses `API_UPSTREAM`, `ICECAST_UPSTREAM`, `NGINX_RESOLVER` and `NGINX_TRUSTED_PROXY`.

### 8.4 Configuration inconsistencies

| Type | Items |
|---|---|
| **Documented in `.env.example` but not passed to any container by Compose** (no effect under Compose) | `CORS_ORIGINS`, `TRUST_PROXY_HEADERS`, `REQUESTS_PER_HOUR`, `TURNSTILE_*`, `TELEGRAM_WEBHOOK_SECRET`, `CLIENT_HARBOR_PASSWORD`, `PURGE_*`, `ANALYTICS_*`, `VOICE_NOTE_*`, `STREAM_*_URL`, `AUDIO_QA_GATE`, `TTS_CACHE*`, `SONG_GAP`, `ARTIST_GAP`, `POLL_S`, `KEEP_HOURS`, `MIN_BUFFER_S`, `MUSIC_DIR`, `LOG_LEVEL`, `DB_AUTO_MIGRATE`, `RJ_MODERATION_MODEL`, `RJ_NER`, `DEEPGRAM_API_KEY`, all `RJ_REALTIME_*`/`RJ_ASR_*`, `RENDER_QUEUE_FALLBACK`, `SENTRY_RELEASE`, `SENTRY_TRACES_SAMPLE_RATE`, `STORAGE_ROOT`, `STORAGE_CACHE_MAX_MB`, `MP3_MOUNT`, `AAC_MOUNT`, `HARBOR_PORT`, `BLANK_THRESHOLD_DB`, all `VAULT_*` (in the base file) |
| **Read in code but missing from `.env.example`** | `REQUIRE_CAPTCHA`, `TURNSTILE_VERIFY_URL`, `LOUDNESS_TARGET_LUFS`, `STREAM_KBPS_DEFAULT`, `RJ_SPACY_MODEL`, `RJ_ASR_DEVICE`, `RJ_ASR_COMPUTE`, `RJ_ASR_THREADS`, `RJ_ASR_VAD`, `AGENTIC_APP_NAME`, `TTS_FALLBACK_DIR`, `ALERT_*`, `CDN_PORT`, `CDN_ORIGIN`, `PROMETHEUS_PORT`, `GRAFANA_PORT`, `ALERTMANAGER_PORT`, `PROBE_*`, `VITE_SENTRY_*`, `LIVEKIT_*` |
| **Value mismatches** | `HLS_DIR` is `/data/hls` in `.env.example` but `/hls` in Compose and k8s. `BLANK_THRESHOLD_DB` is −50 in `.env.example` but −45 in the liq script. `RJ_LLM_MODEL` in `configs/local.env.example` is an old model id, while `.env.example`, Compose and k8s use `claude-opus-5-5`. |
| **Name mismatches** | `PUBLIC_HOSTNAME`→`ICECAST_HOSTNAME` (so `ICECAST_HOSTNAME` in `.env.example` is ignored), `BACKUP_RETENTION_DAYS`→`RETENTION_DAYS`, `WEB_PLAYER_PORT` (`local.env`) vs `AIRJ_WEB_PORT` (code); `SAFE_PLAYLIST_FALLBACK` and `ICECAST_PORT` in `local.env` are read by nothing |
| **Local files (names only checked)** | `ARS/.env` matches `.env.example` except that it lacks `POSTGRES_PASSWORD`. Its LLM keys are identical to the committed ones (hash comparison by the analysis agent). Both `ARS/.env` and `configs/local.env` are gitignored and untracked (verified). |

### 8.5 Safe setup

1. `cp ARS/.env.example ARS/.env`. **First replace the two committed API key values with your own** (after rotation, see §9.1). Then set every password and token to a fresh random value, for example `openssl rand -hex 32`. These are: `ADMIN_TOKEN`, `INTERNAL_TOKEN`, `ICECAST_*_PASSWORD`, `HARBOR_PASSWORD`, `POSTGRES_PASSWORD`, `GRAFANA_ADMIN_PASSWORD`, `MINIO_ROOT_PASSWORD`.
2. For production, prefer the secrets overlay (`ops/compose/docker-compose.secrets.yml`, with files under `ARS/secrets/`) or Vault (`ops/compose/docker-compose.vault.yml`) over plain env variables.
3. If you need a variable from the "not passed" list in §8.4, add it to the relevant service's `environment:` block in `docker-compose.yml`, or add an `env_file:`.
4. For Kubernetes, create a real `ai-rj-secrets` (sealed or external secret). **Remove `02-secret.example.yaml` from `k8s/kustomization.yaml`** before running `kubectl apply -k`.
5. Keep `configs/local.env` free of empty key assignments, or remove it, when using `./airj start` from bash.

---

## 9. Security findings

Each finding cites its evidence. Severity reflects impact in a realistic internet-facing deployment.

### 9.1 Critical findings

| # | Finding | Evidence | Recommendation |
|---|---|---|---|
| S1 | **API keys committed to git and pushed.** The tracked `ARS/.env.example` holds a value in the format of a real Anthropic key (182 characters) at line 10 and a long non-placeholder value at `GOOGLE_API_KEY` (line 18). The values entered history in `81c8f2f`, were removed, then were re-added and are present at HEAD (`e30acb2`). All of these commits are on `origin/main`. The live-stack report claims the keys were blanked; that is not true at HEAD. | `git ls-files` (tracked), `git log -S`, `git branch -r --contains` (verified; values not printed) | **Rotate both keys now.** Replace them with empty placeholders, scrub history (`git filter-repo` plus a force-push, coordinated with the team), and enable GitLab Secret Detection and a pre-commit secret scanner. |
| S2 | **Insecure defaults deploy silently.** Compose falls back to known placeholder values for `ADMIN_TOKEN`, `INTERNAL_TOKEN`, the Icecast source/admin/relay passwords, `HARBOR_PASSWORD`, `POSTGRES_PASSWORD`, `GRAFANA_ADMIN_PASSWORD` and `MINIO_ROOT_PASSWORD`. The admin API is proxied on the public web edge, and Icecast `/admin` is published on port 8000. | `docker-compose.yml:27,29,62-64,102,104,230,298,481` | Use `${VAR:?must be set}` instead of defaults, and add a startup check that refuses placeholder values. |
| S3 | **The k8s kustomization applies the example Secret.** | `k8s/kustomization.yaml:7` | Remove it from the resources list and document the use of an external or sealed Secret. |

### 9.2 High

| # | Finding | Evidence | Recommendation |
|---|---|---|---|
| S4 | **Admin token can be exfiltrated via `?api=`.** The admin console takes its API base from the URL query string and sends `Authorization: Bearer <token>` to it. CSP `connect-src` allows any http(s) host. | `web/src/lib/api.js:7,24`, `LibraryUpload.jsx:16`, `web/nginx.conf:52` | Disable the `?api=` override on the admin page, or allowlist origins. Tighten `connect-src`. |
| S5 | **Weak admin auth model.** One shared static token with no expiry, rotation, roles or per-user identity. The audit actor comes from a client header that anyone can set. The token sits in `sessionStorage`, and CSP allows `'unsafe-inline'` scripts. | `admin_routes.py:36-46`, `AdminApp.jsx:17-21`, `nginx.conf:52` | Introduce real identity (OIDC or SSO), per-user tokens, roles (operator, producer, moderator) and HttpOnly session cookies with CSRF protection. Remove `'unsafe-inline'`. |
| S6 | **Security controls documented but not wired in Compose.** `CORS_ORIGINS`, `TRUST_PROXY_HEADERS`, `TURNSTILE_*`/`REQUIRE_CAPTCHA` and `TELEGRAM_WEBHOOK_SECRET` cannot be set through `.env`. | `docker-compose.yml` (no `env_file`) | Pass them through explicitly. |
| S7 | **Unauthenticated Liquidsoap telnet** binds 0.0.0.0:1234. In Compose every container shares the default network. Anyone who reaches it can push arbitrary files or skip and remove items. | `station.liq:37-39,103-105`; Compose has no `networks:` | Segment the networks, or bind to an internal network only. In k8s the NetworkPolicy restricts it, but see S11. |
| S8 | **Rate limit bypass when the API is reached directly.** `TRUST_PROXY_HEADERS=1` (default) trusts `X-Real-IP`, and uvicorn runs with `--forwarded-allow-ips "*"`. | `api/app.py:67-74`, `api/Dockerfile:28` | Default to off, or restrict to the edge's IP range. Compose binds the API to 127.0.0.1, which limits exposure. |

### 9.3 Medium and low

| # | Finding | Evidence |
|---|---|---|
| S9 | The internal now-playing hook accepts any request that lacks `X-Forwarded-For` when `INTERNAL_TOKEN` is unset, so now-playing metadata can be spoofed. | `api/app.py:436-440` |
| S10 | Voice-note uploads trust the client's `Content-Type` (no magic-byte check). Millisecond filenames can collide and overwrite a file. Form fields have no length limit at the HTTP layer. | `api/app.py:393-404` |
| S11 | The k8s NetworkPolicy blocks api → liquidsoap:1234, so admin emergency, dump, rearm and status fail in k8s. The policy comment wrongly says the API uses command files. | `k8s/07-networkpolicy.yaml:1-25`, `api/api_state.py:323-329` |
| S12 | In k8s, icecast and liquidsoap load the **entire** `ai-rj-secrets` Secret via `envFrom`: DB URL, admin token and LLM keys. | `k8s/04-icecast.yaml:21`, `05-liquidsoap.yaml:29`, `15-*.yaml:37` |
| S13 | Ingress TLS is commented out. There is no HSTS header. No container sets a `securityContext`; the API image runs as root. | `k8s/08-ingress.yaml`, `nginx.conf`, `api/Dockerfile:22-23` |
| S14 | Raw (unscrubbed) listener text, up to 1000 characters, is stored in `moderation_events` and `escalations` and shown to admins. `listen_sessions` and `audit_log` are never purged, despite the 30-day retention claim. | `api_intake.py:71,79-80`, `store.py:814` |
| S15 | Redis has no auth. Loki has auth disabled. Prometheus runs with `--web.enable-lifecycle`. Promtail mounts `docker.sock`. `pg_dump` receives the DB URL with its password on the command line. | `docker-compose.yml:214,280,437`, `ops/loki/loki.yml`, `backup.sh:51` |
| S16 | No WebSocket Origin check, and no subscriber caps on SSE or WS at the app level (nginx caps 10 per IP). | `api/app.py:310-346` |
| S17 | `GET /api/admin/content` discloses the absolute server path of `CONTENT_DIR`. | `admin_routes.py:467` |
| S18 | `README` claims "the Liquidsoap telnet port is not published" (true in Compose), but the k8s Service exposes 1234 and 8005. Harbor 8005 is open to all sources in the NetworkPolicy (`from: []`). | `k8s/05-liquidsoap.yaml`, `07-networkpolicy.yaml:28-29` |

### 9.4 Controls that are in place (positive findings)

- Constant-time token comparisons (`hmac.compare_digest`).
- Path traversal guards on content, history and audio routes (`resolve()` + `relative_to`, extension allowlists, `inside_data_dir`).
- **No raw SQL**: all queries use SQLAlchemy Core.
- No `dangerouslySetInnerHTML`, `innerHTML` or `eval` in the frontend.
- Thorough listener-text sanitising: PII, prompt injection, homoglyphs and zero-width characters.
- Listener text reaches the LLM as quoted data.
- Escalation of self-harm content blocks approval.
- Telegram secret header verification.
- nginx rate limits, body caps, a method allowlist and blocking of `/internal` and `/metrics`.
- The service worker never caches admin or API responses.
- Sentry runs with `sendDefaultPii:false` and strips headers and cookies.
- Turnstile fails closed on network errors when required.
- Optional WAF overlay (OWASP CRS 4.25).

---

## 10. External integrations

| Integration | Purpose | Status | Auth | Timeout / retry / failure handling | Evidence |
|---|---|---|---|---|---|
| Anthropic Messages API | Script writing (structured JSON) | **Active** when a key is present | API key (env) | SDK default timeout; up to 3 attempts per script via the guardrail loop, then template. Raises on `refusal` or `max_tokens`. Beta parameters unverified. | `rj_poc.py:381-409` |
| Anthropic (moderation) | LLM moderation | **Unwired** (heuristic is forced) | API key via `secret()` | Falls back to heuristic on error | `guardrails/moderation.py:126-170`, `station.py:162` |
| Google Gemini (ADK) + MCP stdio servers | Multi-agent script writing | **Experimental** (`LLM=adk`; live call never run) | `GOOGLE_API_KEY` (SDK) | 60 s per generation; MCP 10 s; falls back to template | `adk/adk_llm.py:59-125` |
| Ollama | Local LLM | **Active (opt-in)**; measured too slow on CPU (doc claim) | none | 60 s (script), 120 s (stream) | `llm/ollama.py`, `realtime/llm_stream.py` |
| Microsoft Edge TTS | Default neural TTS | **Active** | none (unofficial endpoint) | 25 s; router failover. Realtime keep-alive relies on **private edge_tts internals**. | `tts/edge.py`, `realtime/tts_stream.py:145-210` |
| Azure Speech | Premium TTS (SSML) | **Configured but not run live** (unverified) | Subscription key + region | 20 s; router failover | `tts/azure.py` |
| ElevenLabs | Premium TTS | Not run live (unverified) | API key | 30 s; consent gate | `tts/elevenlabs.py` |
| Piper, espeak-ng | Local TTS | Active (espeak tested) | — | 60 s (Piper) | `tts/piper.py`, `tts/espeak.py` |
| Open-Meteo | Weather | Active if lat/lon are set | none | 5 s; 15 min TTL; no retry within TTL | `orchestrator/weather.py` |
| RSS / Atom feeds | News headlines | **Disabled by default** (`news_sources.yaml: enabled: false`) | none | 8 s; 15 min TTL | `context/news.py` |
| MusicBrainz | Ingest metadata | Opt-in (`ingest.py --musicbrainz`) | User-Agent | 1 request/s; minimum score 90 | `orchestrator/ingest.py:37-78` |
| Cover Art Archive | Album art | Active (fallback) | none | 302 redirect | `api/api_art.py` |
| Cloudflare Turnstile | CAPTCHA | Optional (off; env not wired in Compose) | Site key + secret | Fails closed when required | `api/api_intake.py:122-146` |
| Telegram Bot webhook | Request intake | Code complete; env not wired | Secret header | Per-chat rate limit | `api/app.py:412` |
| Escalation webhook | Notify moderators | Optional | URL (secret) | 5 s, no retry, logs only | `guardrails/escalation.py:80-110` |
| S3 / MinIO | Media storage | Optional; verified against real MinIO (doc claim) | Access key, or the AWS credential chain | Upload failure → push the local file | `orchestrator/storage.py` |
| Sentry | Error tracking | Optional | DSN | — | `error_tracking.py`, `web/src/lib/sentry.js` |
| PagerDuty / chat webhooks | Alerting | Optional | Routing key / URLs | Alertmanager | `ops/alertmanager/*` |
| radio-browser.info, Xiph YP | Directory listing | Tool, guarded by `--yes` / `ICECAST_YP=1` | — | — | `tools/distribution.py`, `icecast/entrypoint.sh` |
| Deepgram, LiveKit, Asterisk SIP | Live call-in | **Scaffold**, never run | API keys / SIP secrets (placeholders) | Deepgram has no reconnect | `realtime/*` |

No integration implements explicit API-level rate limiting or circuit breaking. Resilience comes from the look-ahead buffer, the fallback chains (TTS router, template writer, generic clips, safe playlist) and the QA gate.

---

## 11. Setup, execution and deployment guide

### 11.1 Prerequisites

| Requirement | Version (from manifests) | Notes |
|---|---|---|
| Docker Engine / Desktop with Compose v2 | Compose ≥ 2.24 for the WAF overlay (`!reset`) | Primary run mode |
| Python | 3.12 in images; 3.10 works locally (tests verified on 3.10.8) | For local runs and tests |
| Node.js | ≥ 20 (images use 22) | Web dev server and build |
| ffmpeg | any recent | Required for rendering and many tests |
| Optional | espeak-ng, Liquidsoap 2.2.4, Icecast 2.4 (for a non-Docker Linux run), kubectl + kustomize | |

Per-OS install steps: `docs/developer-guide/SETUP.md` §2.

### 11.2 Quick start with Docker Compose (documented; marked *verified 2026-10-08* by the authors)

```bash
cd ai-rj-poc-implementation-assets/architecture/station-orchestrator-poc/ai_rj_station
cp .env.example .env          # then fix keys and passwords per §8.5
docker compose up -d --build  # default profile: icecast, liquidsoap, orchestrator, postgres,
                              # redis, api, web, prometheus, grafana (+ volume-init)
# Listen:  http://localhost:8000/live.mp3
# Player:  http://localhost/          Admin: http://localhost/admin.html
python orchestrator/probe.py http://localhost:8000/live.mp3 120   # exit 1 on silence
```

**Optional profiles:**
- `ops`: alertmanager, pushgateway, blackbox, probe, backup
- `logs`: loki, promtail
- `cdn`
- `storage`: minio. Note the Compose comment that Docker Hub no longer serves the `minio/minio` image.
- `ha`: liquidsoap-standby
- `worker`
- `restore`: pitr-restore

**Overlays:**
- `-f ops/compose/docker-compose.secrets.yml`
- `-f ops/compose/docker-compose.vault.yml`
- `-f ops/compose/docker-compose.waf.yml`

### 11.3 Unified CLI (repo root)

| Command | What it actually does | Caveats (verified by reading the scripts) |
|---|---|---|
| `./airj build` / `.\airj.ps1 build` | Create a venv, install `orchestrator/requirements.txt`, make the demo library (bash only) | |
| `./airj start` | Port-conflict check, then `docker compose up -d --build` (default profile). Without Docker it uses `nohup python station.py`. | The `SVC` argument is ignored. Bash loads `configs/local.env` (see §8.1). |
| `./airj run` | Foreground orchestrator | **Broken:** runs `python -m orchestrator.station` (`airj:322`), but `station.py` uses flat imports. Run `cd ARS/orchestrator && python station.py` instead (unverified at runtime). |
| `./airj stop` / `restart` / `status` | Compose down + PID kill / restart / `compose ps` + `status.json` | **`airj.ps1` has no `restart` case**: help lists it, but it reports "Unknown command". |
| `./airj test` | `python -m pytest tests/ -v` in ARS | `airj.ps1` does not check `$LASTEXITCODE` after pytest or compose, so failures report SUCCESS. |
| `./airj web [dev\|build\|preview]` | Vite on `AIRJ_WEB_PORT` (default 3000) | |
| `./airj deploy [compose\|k8s]` | Compose up, or `kubectl apply -k k8s` | k8s applies the example Secret (§9.1, S3). |
| `./airj clean`, `clean-sweep`, `clean-logs` | Remove caches / also the venvs / clear `scripts/.run` | |

### 11.4 Running without Docker (Linux; documented)

```bash
sudo apt install ffmpeg espeak-ng icecast2 liquidsoap gettext-base
pip install -r orchestrator/requirements.txt
./scripts/run_local.sh            # starts icecast, liquidsoap, orchestrator; Ctrl-C stops all
```

Other components:
- **API:** `cd api && uvicorn app:app --port 8080`, with `PYTHONPATH` including `../orchestrator` and `..`.
- **Web:** `cd web && npm ci && npm run dev`, then open `http://localhost:3000`. Vite proxies `/api`, `/ws`, the streams and the playlists.
- **Original POC:** `python orchestrator/rj_poc.py selftest` (offline assertions) or `demo`.

### 11.5 Database

- **SQLite:** created automatically at `DATA_DIR/station.db`.
- **Postgres:** set `DATABASE_URL=postgresql+psycopg://…`. The orchestrator and API auto-migrate on start (`DB_AUTO_MIGRATE=1`).
- **Manual migration:** `cd ARS/orchestrator && alembic upgrade head` (or `alembic -x url=… upgrade head`).
- **Seed:** `python orchestrator/seed_demo_library.py`, or `python scripts/make_demo_library.py`.
- **Ingest your own music:** `python orchestrator/ingest.py <dir> --write --db [--musicbrainz] [--upload]`.

### 11.6 Ports and health checks

| Service | Port | Exposure (Compose) | Health check |
|---|---|---|---|
| Icecast | 8000 | **0.0.0.0** | `GET /status-json.xsl` |
| Liquidsoap telnet / harbor | 1234 / 8005 | internal / `${HARBOR_BIND:-127.0.0.1}` | telnet `airj.status` |
| API | 8080 | 127.0.0.1 | `GET /api/health` |
| Web (nginx) | 80 (`WEB_PORT`) | 0.0.0.0 | `GET /healthz` |
| Prometheus / Grafana / Alertmanager | 9090 / 3000 / 9093 | 127.0.0.1 | built-in |
| MinIO | 9000 / 9001 | 127.0.0.1 | — |
| CDN (profile) | 8088 | 0.0.0.0 | `/cdn-healthz` |
| Orchestrator | **no port** | — | `python healthcheck.py --max-age 120` (`--require-liquidsoap` for readiness) |

Note: `scripts/service-names.txt` wrongly lists the orchestrator on port 8000, which is Icecast's port.

### 11.7 Kubernetes (never applied to a live cluster: `DEPLOYMENT.md` §12)

Before `kubectl apply -k ARS/k8s/`, you must:
1. Replace the `REPLACE_WITH_YOUR_REGISTRY/...:latest` images.
2. Set an RWX `storageClassName` in `03-pvc.yaml`.
3. Set the ingress host and enable TLS in `08-ingress.yaml`.
4. Create a real `ai-rj-secrets` and remove the example Secret from the kustomization.
5. Fix the NetworkPolicy for api → liquidsoap:1234 (S11).
6. Provide kube-prometheus-stack (no Prometheus, Grafana or Alertmanager manifests are included).

Keep the ConfigMap's Liquidsoap script in sync with `python ops/sync_k8s_configmaps.py --check` (verified in sync during this analysis). Validate the configs with `ARS/ops/check_configs.sh` (authors report 18 PASS / 1 SKIP).

### 11.8 Common problems

| Symptom | Likely cause |
|---|---|
| Containers get empty LLM keys or the wrong model when started with `./airj start` | `configs/local.env` overrides `.env` (§8.1) |
| `ModuleNotFoundError: rj_poc` | Orchestrator not started from `orchestrator/` (e.g. `./airj run`) |
| RJ never speaks; only template lines | `LLM` typo, missing key, or `ANTHROPIC_API_KEY` supplied only via `_FILE`/Vault (the script writer reads env only) |
| Admin console shows "Admin API disabled" | `ADMIN_TOKEN` empty (503) |
| `TTS=azure` produces robotic voice | Legacy string path routes non-edge values to espeak (`rj_poc.py:574-588`); use voice profiles in `content/voices.yaml` instead |
| CAPTCHA settings have no effect | `TURNSTILE_*`/`REQUIRE_CAPTCHA` not passed by Compose |
| Admin emergency controls return 502 in k8s | NetworkPolicy blocks api → 1234 |
| Stream silent after orchestrator crash | It should not be: Liquidsoap drains its queue and then plays `data/safe`. Check that `data/safe/*.flac` exists. Runbook: `ARS/docs/runbooks/dead-air.md`. |

Runbooks in `ARS/docs/runbooks/`: on-call, dead-air, safe-mode, failover, restore, secret-rotation, release-rollback. `safe-mode.md` is partly stale: queued RJ items are now removed automatically.

---

## 12. Testing and quality

### 12.1 Suite and execution

- **Framework:** `unittest`-style test cases run with pytest. There is no `pytest.ini`, `pyproject.toml` or `conftest.py`; each module adjusts `sys.path` itself.
- **Command:** `cd ARS && python -m pytest tests/ -q` (or `./airj test`).
- **Verified result (2026-10-12, Python 3.10.8, pytest 9.1.1):** **400 passed, 9 skipped, 689 subtests passed, 31 warnings in 5 min 36 s.** Run with `-p no:cacheprovider`; the git working tree was unchanged afterwards.
- **Skipped tests and what they need:**

  | Count | Requires |
  |---|---|
  | 5 | `AIRJ_TEST_PG_URL` (Postgres) |
  | 1 | `arq` + `AIRJ_TEST_REDIS_URL` |
  | 2 | `RUN_LLM_REGRESSION=1` + `ANTHROPIC_API_KEY`, or `=ollama` |
  | 1 | `AIRJ_NETWORK_TESTS=1` (Cloudflare) |

- **Warnings:** ADK experimental-feature and `MCPTool` deprecation warnings from google-adk.

| Test module | Tests | Covers |
|---|---|---|
| `test_api.py` | 54 | Admin auth, intake, honeypot, rate limit, escalation, segment lifecycle, path traversal, content validation, internal token, SSE, metrics, purge, Liquidsoap controls, upload, clocks, beacons, art, playlists, CAPTCHA |
| `test_realtime.py` | 47 | Chunker, VAD, live moderation, consent, delay/dump, latency, barge-in, Edge streaming, Ollama streaming (fakes) |
| `test_clock_selector.py` | 36 | Clocks, rotation over a simulated day, explicit/licence/language rules, relaxation, BPM and energy, MusicBrainz, ingest |
| `test_guardrails.py` | 31 | Normalisation, sanitising, blocklists, moderation, fact check, repetition, escalation |
| `test_tts_audio.py` | 29 | Router failover, consent, Piper licence, SSML, prosody, loudness, ducking, QA |
| `test_models.py` | 26 | Store, lifecycles, purge, embeddings, sessions, Alembic vs metadata |
| `test_station_programs.py` | 24 | Approval hold, urgent, play log, segment kinds, sponsors, news timing, QA gate, show length |
| `test_station.py` | 23 | Selector, buffer accounting against a fake Liquidsoap, restart, safe/mute, fallback, requests |
| `test_tools.py` | 20 | Soak, load test, panel, LLM eval, bake-off, demo clip |
| `test_content_llm.py` | 18 | Content registry, context, template and Anthropic adapters |
| `test_adk_integration.py` | 15 | TF-IDF, MCP subprocesses, agent wiring, no-key fallback |
| `test_distribution.py` / `test_storage.py` | 14 / 14 | Playlists and directories / local + S3 storage |
| `test_vault_secrets.py` | 11 | AppRole, KV v2, TTL, outage fallback |
| `test_worker.py` / `test_healthcheck.py` / `test_prompt_regression.py` | 9 / 8 / 8 | Render queue / health probes / 200-context golden set |
| `test_core_boilerplate.py` / `test_persona_versions.py` / `test_models_postgres.py` / `test_redteam.py` | 7 / 6 / 5 / 4 | Framework / persona A/B / Postgres / 81 adversarial cases |

### 12.2 Coverage gaps (critical areas without tests)

1. **The entire web frontend:** no unit, component or e2e tests, no linter, and no `test` script in `package.json`.
2. **CI does not run the tests.** `.gitlab-ci.yml` has only Auto DevOps and SAST, so there is no pytest, web build, `check_configs.sh` or ConfigMap sync check.
3. **The release-loop defects in §5.2** (partial push failure, stranded `scheduled` requests): no regression tests.
4. Liquidsoap script behaviour, Prometheus rules (no `promtool test rules`), the nginx config and the k8s manifests: static checks only.
5. Real ASR adapters, LiveKit, SIP, `asr_bench.py`, `call_stats.py`, `ops/probe/probe_push.py`, `sync_k8s_configmaps.py`, backup and restore scripts.
6. The WebSocket endpoint, and the live Anthropic and Gemini paths (skipped or untested).
7. Postgres-specific behaviour, unless `AIRJ_TEST_PG_URL` is provided.

**Business rules that most need explicit tests:**
- re-screening at air time;
- the "only `plain` survives expiry" behaviour (decide whether it is intended);
- the sponsor hourly cap across restarts;
- retention coverage of `listen_sessions`;
- guardrail checks on template fallback output.

### 12.3 Documentation accuracy

| Claim | Location | Actual |
|---|---|---|
| "47/47 tests passing", "19 passed", "All 62 tests", "19 tests" | `README.md:113`, `ARS/README.md:91`, `START_HERE.md:94`, `DEPLOYMENT.md:125`, `docs/architecture/STATION_ORCHESTRATOR_POC.md:75` | 409 tests (400 pass + 9 skip) |
| 93 red-team cases | `docs/tasks/progress.md:193,247` | 81 in `tests/data/redteam.yaml` |
| "Known limits" (SQLite instead of Postgres, no WebSocket, no SSML, Docker untested) | `ARS/README.md:101-114` | All of these now exist |
| `.env.example` keys "blanked now" | `live_stack_verification_2026-10-08.md:231` | Present at HEAD |
| Player at `web/player.html` | `progress.md:168` | `web/public/player.html` |
| "20/20 headless Chrome checks" | `progress.md:91` | No script committed |
| `cd tests && python -m unittest discover` | `START_HERE.md:56`, release runbook | May fail on `test_core_boilerplate.py`'s package import (unverified) |
| API file table and WebSocket path | `ARS/api/README.md` | Missing three modules; wrong WebSocket path |

---

## 13. Implementation gaps, open questions and next steps

### 13.1 Implementation gaps summary

| Area | Gap | Type |
|---|---|---|
| Release loop | Duplicate push on partial failure; requests stuck in `scheduled`; link and show slots lose their music on expiry | Defect |
| Guardrails | Template fallback not re-checked; Anthropic moderation unreachable from the station; persona `banned_phrases` not enforced | Partial |
| Selection | Similarity and embeddings never influence picks; `tracks.active` ignored by playout (sidecars are the source of truth) | Unwired |
| Sponsors | Hourly counter lives in memory (resets on restart, counts failed renders); show sponsor block is LLM-written, contrary to policy; promo slot `id:` ignored | Defect / partial |
| Data | `usage_events.cost_usd` always 0; `listener_requests.track_id` never set; `listen_sessions` not purged; SQLite FK enforcement off | Partial |
| Observability | Orchestrator has no metrics endpoint; nothing writes `probe.json`; Grafana and Loki unverified | Partial |
| Secrets | Script writer bypasses Vault and `_FILE`; Vault not in k8s | Partial |
| ADK | Live model call untested; persona prompt not passed; listener MCP uses weak moderation; separate rotation state | Experimental |
| Realtime | LiveKit, SIP and Deepgram never run; no delay-line → Liquidsoap bridge | Scaffold |
| Platform | No RBAC; no multi-station support; no mobile app; k8s never applied; CI has no tests | Missing |
| Duplication | Three daypart implementations; two template writers; two `check_script`; two RAG stores; legacy `requests.jsonl` path; `adk/core/*` shims; two safe-mode mechanisms | Tech debt |

### 13.2 Prioritised next steps

| Priority | Action |
|---|---|
| **P0 (now)** | 1. Rotate the Anthropic and Google keys; blank `.env.example`; scrub git history; enable secret scanning. 2. Remove placeholder fallbacks from Compose (`${VAR:?}`) and drop `02-secret.example.yaml` from the kustomization. 3. Remove or allowlist the admin `?api=` override and tighten the CSP. |
| **P1 (before any public deployment)** | 4. Add an `env_file:`, or pass through the missing security variables (CORS, proxy trust, Turnstile, Telegram, retention). 5. Fix the `_release` idempotency and stranded-request defects, with regression tests. 6. Add a CI job: pytest, `npm ci && npm run build`, `ops/check_configs.sh`, `sync_k8s_configmaps.py --check`. 7. Fix the k8s NetworkPolicy for API → Liquidsoap, and scope the Secrets per pod. 8. Make the script writer use `paths.secret("ANTHROPIC_API_KEY")`. |
| **P2** | 9. Real admin identity and roles (OIDC, per-user audit). 10. Run guardrails on template output; honour `RJ_MODERATION` in `Guard`. 11. Persist the sponsor counters in the DB; enforce verbatim paid reads in show blocks. 12. Extend the retention purge to `listen_sessions`; scrub PII before storing moderation and escalation text. 13. Fix the CLI (`airj run`, `airj.ps1 restart`, exit-code checks, `local.env` precedence). 14. Bring READMEs and test counts in line with the code. |
| **P3** | 15. Decide on similarity-based selection and either wire `like=` or remove it. 16. Consolidate the duplicated modules. 17. Add frontend tests (Vitest + Playwright, and commit the headless checks). 18. Validate the Anthropic beta parameters and the ADK path against live APIs. |

### 13.3 Unresolved questions (for the product owner and tech lead)

1. **Keys:** were the committed Anthropic and Google keys live production keys, and have they been rotated? Who owns rotation?
2. Should the `tracks` table, rather than the sidecar files, be the source of truth for playout (licence and `active` gating)?
3. Is dropping a link or show slot's music on approval timeout intended, or should the song survive?
4. Which client decisions (ADR-0001 language, ADR-0002 licensing, ADR-0003 engines) are still pending sign-off? All ADRs are marked DRAFT.
5. Is `requests.jsonl` still needed, given that it bypasses DB moderation?
6. Is the ADK path a product direction or a demonstration? If a direction, what is the plan for live testing and persona parity?
7. What is the target production platform: a single VM with Compose (cloud-init exists) or Kubernetes?
8. Which roles need separate permissions in the admin console (operator, producer, moderator, privacy officer)?
9. Should usage costs be computed (price table) so that the `AI cost` KPI and `airj_usage_cost_usd_24h` are meaningful?
10. What component is meant to write `probe.json` for the API metrics, given that the probe pushes to Pushgateway instead?

---

## 14. Analysis scope and verification log

### 14.1 Inspected

- **Every tracked non-media file** under `ARS/`: `orchestrator/` (all packages), `api/`, `web/` (src, public, config, nginx), `realtime/`, `liquidsoap/`, `icecast/`, `content/`, `data/music/*.json`, `k8s/`, `ops/`, `scripts/`, `tools/`, `tests/`, and the `docs/` decisions, reports and runbooks.
- **Repo root:** `README.md`, `airj`, `airj.ps1`, `airj.cmd`, `scripts/`, `configs/local.env.example`, `.gitlab-ci.yml`, `.gitignore`, `templates/agentic-project/` (briefly).
- **Docs:** `docs/tasks/*.md`, `docs/developer-guide/*.md`, `docs/architecture/STATION_ORCHESTRATOR_POC.md` (skimmed), and the original POC `single-song-ducking-poc/rj_poc.py`.
- **Local untracked files:** `ARS/.env` and `configs/local.env`, inspected for **variable names and set/empty state only**. Values were not printed or recorded.

### 14.2 Not inspected

- Binary documents: `docs/plan/*.pdf|.docx`, `overview.docx`, `docs/presentation/*.pptx`, `docs/technologies/*.pdf`, `docs/skills/*.pdf`.
- 65 audio and image files.
- `ARS/docs/architecture_adk_mcp_rag.svg`.
- Generated output in `out/`.
- `node_modules` (not installed).

### 14.3 Checks executed

| Check | Result |
|---|---|
| `python -m pytest tests/ -q -p no:cacheprovider -rs` (Python 3.10.8, system site-packages) | 400 passed, 9 skipped, 689 subtests, 5 min 36 s |
| `git ls-files`, `git log -S` (key-pattern history), `git branch -r --contains` | Committed key-format values confirmed at HEAD and on `origin/main` (values not printed) |
| `python ops/sync_k8s_configmaps.py --check` (run by an analysis agent) | ConfigMap script in sync |
| `git check-ignore` on `ARS/.env`, `configs/local.env` | Both ignored, neither tracked |
| Source spot checks of key findings | Confirmed: `station.py:162` (heuristic moderator), `rj_poc.py:45` (top-level import), `web/src/lib/api.js:7` (`?api=`), `api/app.py:433-442` (internal hook), `station.py:1112-1175` (release loop), `admin_routes.py:36-46` (auth), `api_intake.py:169` (`fmt.rate` should be `sample_rate`; harmless fallback to 16 kHz), no `env_file` in Compose, kustomization includes the example Secret, NetworkPolicy blocks api→1234, `airj.ps1` lacks `restart`, `airj:322` uses `-m orchestrator.station` |

### 14.4 Not executed

- Docker Compose, Kubernetes, Liquidsoap and Icecast were not started.
- No live LLM, TTS, ASR or other third-party calls were made.
- No frontend build or lint was run (Node modules not installed).
- No Postgres or Redis test runs.
- `ops/check_configs.sh` was not run.

Statements about runtime behaviour in those areas are either cited as *doc claim* or marked *unverified*.

**Repository state after the analysis:** the only change is this new file, `docs/project-analysis.md`. `docs/plan/Overview.docx` shows as modified, but Word holds a lock file on it (`~$erview.docx`), so that change comes from the document being open in Word, not from this analysis.
