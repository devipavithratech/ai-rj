# Arffy AI-RJ — Developer Guide

How the station code is organised, how a segment gets from the format clock to the air, and how to change or extend it safely. To install the toolchain and run the station, see [SETUP.md](SETUP.md). Task status is in [progress.md](../tasks/progress.md).

`<POC>` below means `ai-rj-poc-implementation-assets/architecture/station-orchestrator-poc/ai_rj_station`. Every path is relative to `<POC>` unless it says otherwise.

---

## 1. Architecture at a glance

```text
 content/*.yaml ─┐                       ┌──────────── orchestrator (Python) ────────────┐
 music library ──┤  (storage.py: local   │ clock slot → selector → context builder → LLM │
 requests (DB) ──┤   or S3/MinIO)        │ → guardrails → TTS router (tiers, cache)       │
 weather/news ───┘                       │ → FX → duck/bed mix → audio QA gate → segment  │
                                         └──────────────┬─────────────────────────────────┘
                                                        │ telnet push (+ urgent queue)
   admin console / player (web/, React) ◄── api/ (FastAPI) ◄── on-air POST ── Liquidsoap 2.2.4
                    │                         │                                   │
                    └──── /api, SSE, WS ──────┘           Icecast (/live.mp3, /live.aac) + HLS (nginx)
```

- **orchestrator/station.py** is the programming loop. It keeps `TARGET_BUFFER_S` (default 600 s) of finished audio queued in Liquidsoap, so an LLM or TTS call never has to finish "just in time".
- **Liquidsoap** (`liquidsoap/station.liq`) plays the queue. Its fallback order is: harbor live input → urgent queue → main queue → safe playlist, with blank detection that switches to an emergency jingle.
- **api/** is the only writer outside the orchestrator. It shares the database with the orchestrator, plus flag files in `DATA_DIR` (`SAFE_MODE`, `MUTE_RJ`, `commands/*.json`).
- **Postgres 16** (with pgvector) is the system of record in compose and k8s. SQLite is used for local runs and tests. **Redis** fans out now-playing data and backs the optional render queue.

## 2. Running the station

Run every `./airj` command from the repository root: Git Bash on Windows, or a terminal on Linux/macOS. In Windows PowerShell, use `.\airj.ps1 <command>` instead. Each command ends with an **AI-RJ COMMAND STATUS REPORT** showing SUCCESS or FAILED, the exit code and the duration. [SETUP.md](SETUP.md) has the full toolchain install steps and troubleshooting.

### Step 1: Install the prerequisites
Supported hosts: **Windows 10 22H2 / 11** (WSL2), **macOS 13+** (Apple Silicon or Intel) and **Linux** (Ubuntu 22.04/24.04, Debian 12, Fedora 39+/RHEL 9; x86-64 or arm64). The station always runs as Linux containers, so the host OS only affects the CLI, tools and tests. [SETUP.md §2](SETUP.md#2-prerequisites--toolchain-setup) has the version table and the install steps for each OS.

| Tool | Why it is needed |
|---|---|
| Python 3.10–3.12 | Orchestrator, API, tools and tests |
| ffmpeg + ffprobe on `PATH` | Every audio step: decoding, voice FX, ducking, loudness and QA |
| Docker with Compose v2 (Docker Desktop on Windows/macOS; Docker Engine or Desktop on Linux) | Liquidsoap and Icecast only run as Linux containers here, so the full station needs Docker |
| Node.js 20/22 LTS | Only for `./airj web` (UI development) |

Check them with `python --version` (`python3 --version` on macOS/Linux), `ffmpeg -version`, `docker compose version`, `docker info` and `node --version`. Docker must report a running engine before you continue: **Engine running** in Docker Desktop, or `systemctl status docker` on Linux (and your user in the `docker` group).

### Step 2: Configure
```bash
cp configs/local.env.example configs/local.env      # Windows PowerShell: Copy-Item configs\local.env.example configs\local.env
```
Edit `configs/local.env`. The settings you will most often change:

| Setting | What it does |
|---|---|
| `LLM=template` | Writes scripts offline with the template writer. No API key needed; the best choice for a first run |
| `LLM=anthropic` + `ANTHROPIC_API_KEY` | Uses Claude for scripts (`RJ_LLM_MODEL`, default `claude-opus-5-5`). `LLM=auto` picks Claude when a key is set |
| `ADMIN_TOKEN`, `ADMIN_TOKEN_ENABLED` | Break-glass Super Admin login (Bearer token, or "Use the emergency admin token" on the sign-in page). Set `ADMIN_TOKEN_ENABLED=0` once named accounts exist |
| `ADMIN_BOOTSTRAP_EMAIL`, `ADMIN_BOOTSTRAP_PASSWORD` | Optional: on first start with no accounts, create this Super Admin (password change forced at first sign-in). Remove the password afterwards |
| `AUTH_*` | Admin sessions and sign-in: idle timeout, max lifetime, lockout, password length, cookie `Secure` flag (see `.env.example`) |
| `WEB_PORT` | Host port for the player and admin console (default `80`) |
| `TTS_VOICE`, `TZ` | Default voice and the station's time zone |

Put quotes around values that contain spaces, e.g. `WEATHER_TEXT="29 degrees and partly cloudy"`. `./airj` reads `configs/local.env`. A plain `docker compose up` reads `<POC>/.env` instead, so keep the two in step if you use both.

### Step 3: Build the Python environment
```bash
./airj build
```
This creates `venv/`, installs `orchestrator/requirements.txt` and generates the synthetic demo music library under `data/music` if it is missing.

### Step 4: Run the tests
```bash
./airj test                      # full suite, about 5 minutes: 400 passed, 9 skipped
./airj test tests/test_api.py    # a single file; extra arguments go to pytest
```
The 9 skipped tests need optional services (a test Postgres, Redis with Arq, or a real LLM). §7 shows how to switch them on. A green run means the pipeline, mixing, guardrails and API work on your machine.

### Step 5: Start the full station (Docker)
```bash
./airj start
```
First, the command checks that ports `8000`, `8080` and `WEB_PORT` aren't held by another compose project. Then it runs `docker compose up -d --build` for the `ai-rj` project. The first build takes several minutes.

Running `./airj start` again while the stack is up changes nothing. The scripts set `BUILDX_NO_DEFAULT_ATTESTATIONS=1`, so an unchanged build gives the same image and Compose leaves the running containers alone. Docker's default provenance attestation adds a build timestamp; before this setting, every build got a new image ID and Compose recreated icecast, api, orchestrator and web, dropping listeners. If you run `docker compose up --build` by hand, export that variable first.

Compose reads `ANTHROPIC_API_KEY` and `GOOGLE_API_KEY` from your shell before `.env`. Starting from a shell where these differ from the last start recreates `api` and `orchestrator`. With `LLM=auto`, a key in the shell also switches script writing to paid Claude calls.

What starts:

| Service | Role |
|---|---|
| `postgres`, `redis` | Database (migrated to the latest schema automatically on start) and now-playing fan-out |
| `orchestrator` | Renders segments and keeps about 10 minutes of audio queued in Liquidsoap |
| `liquidsoap` | Plays the queue; falls back to the safe playlist so the stream is never silent |
| `icecast` | Serves the streams on `:8000` |
| `api` | Admin and public API on `127.0.0.1:8080` |
| `web` | nginx: player, admin console, `/api` proxy and HLS on `WEB_PORT` |
| `prometheus`, `grafana` | Metrics on `127.0.0.1:9090` and dashboards on `127.0.0.1:3000` (user `admin`, password `GRAFANA_ADMIN_PASSWORD`) |

The orchestrator renders its first items in the first minute. Until then, Liquidsoap plays the safe playlist.

### Step 6: Listen and use the station
| Open | What you get |
|---|---|
| `http://localhost/` | Listener player (HLS, falling back to MP3), now playing, request form, voice notes |
| `http://localhost/admin.html` | Admin console. Sign in with your admin account (create the first one with `./airj admin create`); emergency fallback: `ADMIN_TOKEN` |
| `http://localhost:8000/live.mp3` / `/live.aac` | The raw streams, e.g. for VLC |
| `http://localhost:8080/docs` | API reference (OpenAPI) |
| `http://localhost:3000/` | Grafana station dashboard: buffer, LLM/TTS latency and error rates, listeners, loudness |
| `http://localhost:9090/` | Prometheus: raw metrics and alert state |

A quick end-to-end check:
1. Press **Play** in the player. After a few songs you should hear the RJ intros and spoken segments.
2. Send a dedication from the player form. Approve it in **Admin → Requests**. It airs in the next dedication slot.
3. In **Admin → Live**, try **Mute RJ** and **Skip**. The player updates within a few seconds.

### Step 7: Watch it run
```bash
./airj status                                    # containers, buffer level, now playing, 30-minute rundown
cd <POC> && docker compose logs -f orchestrator  # every rendered item, QA result and push
cd <POC> && docker compose logs -f liquidsoap    # "ON AIR: <kind> | <artist> - <title>" for each item
```
`buffered_s` close to `600` in the status output means the look-ahead buffer is full and the station is healthy. `storage` shows the media backend and how many rendered segments were published to it. On S3/MinIO, `publish_failures` should stay at 0.

### Step 8: Stop
```bash
./airj stop
```
This brings the `ai-rj` compose project down. The data volumes (database, Redis, HLS) are kept, so the next `./airj start` continues where it left off.

### Running without Docker
These run on any machine with Python and ffmpeg. Liquidsoap is not needed. From `<POC>`:

| Command | What it shows |
|---|---|
| `python orchestrator/rj_poc.py demo --llm template` | One song with an RJ intro ducked over it. Writes FLAC/MP3 and the measurements to `out/` |
| `python orchestrator/rj_poc.py selftest` | The PoC self-test (18 checks, no network) |
| `python tools/soak.py --render --hours 1` | The whole station: clocks, script writer, TTS, mixing, guardrails and QA, against a telnet stand-in for Liquidsoap. It runs faster than real time and writes a report to `docs/reports/` |
| `python tools/soak.py --simulate 24` | 24 hours of the scheduling loop with a fake renderer and injected failures |

`./airj run orchestrator` starts the orchestrator in the foreground for debugging. It needs a Liquidsoap it can reach at `LS_HOST`:`LS_PORT` (default `liquidsoap:1234`). The compose stack does not publish that port, so use it with a native Liquidsoap (`scripts/run_local.sh` on Linux). For debugging inside Docker, read the container logs instead (Step 7).

### Working on the web UI
```bash
./airj web            # Vite dev server with hot reload on :3000 (AIRJ_WEB_PORT to change)
./airj web build      # production build into web/dist (what the nginx image serves)
```
The dev server proxies `/api` to `:8080` and `/live.mp3` to `:8000`, so start the stack first (Step 5). HLS is only served by nginx, so under the dev server the player uses MP3.

Grafana runs in the core stack on port 3000, so while the stack is up `./airj web` stops with "port 3000 is already in use". Pick another port: `AIRJ_WEB_PORT=3001 ./airj web` (PowerShell: `$env:AIRJ_WEB_PORT=3001; .\airj.ps1 web`).

### Optional extras
From `<POC>`:
- Alerting and probes: `docker compose --profile ops up -d` starts Alertmanager, Pushgateway, the blackbox exporter, the listener probe and backups. Prometheus and Grafana are already in the core stack.
- CDN stand-in: `docker compose --profile cdn up -d`, then listen at `http://localhost:8088/hls/live.m3u8` (`CDN_PORT`). It caches HLS segments and keeps serving them while the origin is down (`ops/cdn/nginx.conf`).
- Object storage: `docker compose --profile storage up -d` starts MinIO. Then set `STORAGE_BACKEND=s3` and the `S3_*` settings on the orchestrator. Docker Hub no longer serves the pinned `minio/minio` image, so mirror it or use another S3-compatible store.
- Standby playout: `docker compose --profile ha up -d`.
- Out-of-process rendering: `docker compose --profile worker up -d`, with `RENDER_MODE=queue`.
- Alert and Sentry tests without real accounts: `scripts/dev_sink.py` records Sentry events, PagerDuty calls and webhooks. Its header lists the settings that point the station at it.

[SETUP.md §5](SETUP.md#5-developer-notes) lists every optional feature and its settings.

### Settings added on 2026-10-09
| Setting | Where | What it does |
|---|---|---|
| `persona_version` / `persona_ab` | `content/programs.yaml`, per program | Pin a persona version, or split new scripts between versions by weight (A/B). Usually set from the admin console |
| `sponsor_label` | `content/station.yaml` | Spoken before every paid sponsor read. Default `"Sponsored by {name}."` |
| `LOUDNESS_TARGET_LUFS` | Liquidsoap (compose default `-15`) | On-air loudness target. Keep it between -20 and -12 |
| `STORAGE_CACHE_MAX_MB` | orchestrator (default `20000`) | S3/MinIO local cache cap. The janitor evicts least-recently-used files, never queued ones |
| `STREAM_KBPS_DEFAULT` | api (default `128`) | Bitrate assumed for the bandwidth estimate when Icecast reports none |
| `REQUIRE_CAPTCHA` | api (default off) | With `1`, request and voice-note submissions are refused without a verified Turnstile token. With no `TURNSTILE_SECRET` set, all submissions are refused. Turn it on in production |
| `BUILDX_NO_DEFAULT_ATTESTATIONS` | set by `airj` / `airj.ps1` | Repeatable image builds (see Step 5) |

`docker-compose.yml` does not yet pass `TURNSTILE_SECRET`, `TURNSTILE_SITEKEY` or `REQUIRE_CAPTCHA` to the `api` service. To use CAPTCHA under compose, add them to its `environment:` block.

## 3. Module map

| Area | Path | What lives there |
|---|---|---|
| Loop | `orchestrator/station.py` | `Station` (tick loop, buffer accounting, review holds, timed slots, safe mode / mute RJ, publishing rendered segments to storage, janitor incl. storage-cache pruning), `Renderer` (adds TTS-cache hits and LLM token counts to each render report), `create_station()` |
| PoC core | `orchestrator/rj_poc.py` | LLM adapters (Anthropic structured output), `count_tokens()` / `token_totals()`, `generate_script()` retry/fallback loop, `synthesize()`, `duck_mix()`, voice FX |
| Call stats | `orchestrator/call_stats.py` | Rolling LLM/TTS latency p95 and error rates, written to `status.json` and exported on `/metrics` |
| Programs | `orchestrator/programs/registry.py` | Programs, personas and persona versions (A/B split), voices, sponsors (`Sponsor.on_air_text()` adds the sponsored label), consent |
| Clock | `orchestrator/clock/format_clock.py`, `content/clocks/*.yaml` | Format clocks, dayparts, conditional slots, hard-timed slots (`timed:` in `schedule.yaml`, e.g. news at :00/:30) |
| Selector | `orchestrator/selector/` | `rules.py` (hard constraints + soft scoring), `similarity.py` (embeddings; pgvector on Postgres), `rundown.py` (30-minute dry run) |
| Context | `orchestrator/context/` | Context builder, RSS news (3–5 headlines), trivia |
| Segments | `orchestrator/segments/` | `spoken.py` (length rules per kind), `show.py` (long-form), `back_announce.py` (voice over the previous song's outro) |
| LLM | `orchestrator/llm/`, `orchestrator/adk/` | Persona prompt wrapper, Ollama, template writer, optional Google ADK multi-agent writer |
| Guardrails | `orchestrator/guardrails/` | Sanitise, moderation, blocklists, fact check, repetition, escalation |
| TTS | `orchestrator/tts/` | Engines (edge, Azure, ElevenLabs, Piper, eSpeak), `router.py` failover, `ssml.py`, `prosody.py`, `tiers.py` (voice tiers), `cache.py` (rendered-voice cache) |
| Audio | `orchestrator/audio/` | Analysis, loudness, FX chain, mixing, jingles, `qa.py` (gating checks incl. bed-ducking measurement) |
| Data | `orchestrator/models/` | SQLAlchemy tables (`db.py`), `Store` (`store.py`), Alembic migrations |
| Storage | `orchestrator/storage.py` | `LocalStorage` / `S3Storage` (`STORAGE_BACKEND`) for the library and rendered segments, with a local cache that playout reads |
| Worker | `orchestrator/worker.py` | Optional Arq render queue (`RENDER_MODE=queue`) |
| Secrets | `orchestrator/paths.py`, `orchestrator/vault_secrets.py` | `secret()` reads `NAME_FILE`, or Vault KV v2 when `VAULT_ADDR` is set |
| Errors | `orchestrator/error_tracking.py` | Optional Sentry (`SENTRY_DSN`), used by the orchestrator and API |
| API | `api/` | `app.py` (incl. the Icecast poller: listeners and estimated bandwidth), `admin_routes.py`, `admin_personas.py` (persona versions, A/B), intake (Turnstile CAPTCHA), metrics, album art (`api_art.py`), playlists (`api_distribution.py`) |
| Web | `web/src/player`, `web/src/admin` | Listener player (HLS/MP3, voice recorder, CAPTCHA, listen beacons, album art) and admin console (`tabs/PersonaVersions.jsx` inside the Content tab) |
| Realtime | `realtime/` | Call session, streaming ASR/LLM/TTS, sentence chunker, delay line, consent, latency bench |
| Tools | `tools/` | Soak (`--simulate`, `--render`), load test, TTS bake-off, LLM eval, ASR bench (`asr_bench.py`), tone score, distribution kit, listening panel |
| Ops | `ops/`, `k8s/`, `docker-compose.yml` | Monitoring, Alertmanager config renderer (`ops/alertmanager/entrypoint.sh`), CDN stand-in (`ops/cdn/`), WAF and Vault overlays, config checks, manifests |

## 4. How a spoken segment reaches the air

1. **Slot.** `Station.tick()` asks the format clock for the next slot of the current program. A hard-timed slot (news) pre-empts the clock: within `TIMED_FILL_S` of the boundary, music is chosen to fill the gap exactly.
2. **Mode checks.** In `SAFE_MODE`, no LLM or TTS runs and Liquidsoap plays the safe rotation. In `MUTE_RJ`, music, jingles and produced promos continue but no spoken item is generated.
3. **Context.** `context/builder.py` collects the previous and next track, weather, news, trivia, approved requests, the persona and the allowed facts.
4. **Script.** `generate_script()` calls the program's LLM (through `PersonaLLM`) and runs the guardrail checker. It regenerates up to 3 times, then falls back to the template writer. Verbatim reads (promo, sponsor, disclosure, urgent) skip the LLM. A paid sponsor read (`sponsors.yaml` `kind` other than `house`) starts with the station's `sponsor_label` ("Sponsored by {name}.") unless the copy already mentions a sponsor. Each script uses the persona version chosen for its program: `persona_version`, or an A/B split set by `persona_ab`.
5. **Length.** `segments/spoken.py` `LENGTH_RULES` (weather 20–40 s, dedication 15–30 s, news 45–90 s, back-announce 5–10 s) sets the word budget. After TTS, a line that is too long or too short is regenerated, adjusted or padded with a bed.
6. **Voice.** `TTSRouter.with_tier()` picks the premium or economy voice for the item kind or program (`content/voices.yaml`), applies SSML and the lexicon, and fails over between engines. The voice cache returns an earlier identical render when there is one.
7. **Mix.** Voice FX, then `duck_mix` (talk over a song intro or outro) or a bed mix.
8. **QA gate.** `audio/qa.py` checks loudness, true peak, clipping, silence, length and ducking depth. A failure is rendered once more. A second failure is logged as a `failed` segment and replaced by music or a fallback clip (`AUDIO_QA_GATE=0` only logs).
9. **Record and push.** A `segments` row is written with the context (including `program.persona_version`), script, verdicts, `llm_model`, `tts_voice` and `ssml`. `usage_events` gets the script, TTS characters, cache hits, and LLM input/output tokens for every attempt, including rejected ones. On S3/MinIO the rendered file is uploaded first and Liquidsoap gets the cached copy. A failed upload is logged and the local file is pushed instead, so storage never blocks air. Programs with `approval: required` hold the item in `pending_review`. Otherwise it is pushed to Liquidsoap. Start and end of air are written to `play_log` (promos as `ad`; paid reads are titled "Sponsored: <name>"). The selector's separation rules read `play_log`.

## 5. Data model and migrations

- Tables are defined in `orchestrator/models/db.py`. Postgres-only types go through TypeDecorators: `JsonText` is JSONB on Postgres and TEXT on SQLite; `TextList` is TEXT[] with a GIN index on Postgres and comma-separated TEXT on SQLite. Code reads the same Python values on both.
- Migrations:
  - `0001_initial`
  - `0002_pg_types_embeddings_sessions`: JSONB/TEXT[] conversion, `track_embeddings` (pgvector `vector(36)` + HNSW index, skipped when the extension isn't available), `listen_sessions`.
- Upgrade an existing database: `cd orchestrator && alembic upgrade head`. The database comes from `DATABASE_URL` or `DATABASE_URL_FILE`.
- When adding a column: add it to `db.py` and write a new revision under `models/migrations/versions/`. Check that `compare_metadata` is empty on both SQLite and Postgres (`tests/test_models.py`; Postgres runs in `tests/test_models_postgres.py` with `AIRJ_TEST_PG_URL`).
- Listener data retention: `Store.purge_listener_data(days, consent_audio_dir=...)` runs daily (`PURGE_LISTENER_DATA_DAYS`). It also removes expired consent records and consent audio.

## 6. Common changes

| I want to… | Do this |
|---|---|
| Add a spoken segment kind | Add it to `SPOKEN_KINDS` in `station.py` and to the clock slot kinds in `clock/format_clock.py`. Add a prompt in `rj_poc.py`, a template line in `llm/template.py`, a length rule in `segments/spoken.py`, a QA duration in `audio/qa.py` and a tier in `content/voices.yaml`. Add a prompt-regression case in `tests/test_prompt_regression.py`. |
| Change a clock | Edit `content/clocks/*.yaml`, or use **Admin → Library & clocks → Clock editor**, which validates and keeps history. |
| Add a TTS engine | Subclass `tts/base.py` `TTSEngine`, register it in `tts/router.py` and reference it from `content/voices.yaml`. |
| Add an LLM backend | Implement the writer interface used by `llm/factory.py` (see `llm/ollama.py`) and add it to the `LLM=` switch. |
| Add an admin action | Add the route in `api/admin_routes.py`, write an audit entry the way the existing routes do, add the button in `web/src/admin/tabs/` and a test in `tests/test_api.py`. |
| Change `station.liq` | Run `ops/check_configs.sh` (type-checks against `savonet/liquidsoap:v2.2.4`), then `python ops/sync_k8s_configmaps.py`. |
| Try a persona variant | In **Admin → Content → Persona versions & A/B**, press **New version from this** and edit the copy. Then set the program to **One version** or **A/B split** and compare results in the **A/B results** table. Changes apply to new scripts without a restart. |
| Add a sponsor | Add an entry to `content/sponsors.yaml` (`kind: sponsor`, dates, programs, `max_per_hour`). Change the spoken label with `sponsor_label` in `content/station.yaml`. |
| Add an env var | Read it in `Config.from_env()` (or the API settings) and document it in `.env.example`. Pass it through in `docker-compose.yml` and the k8s ConfigMap. Secrets use `NAME_FILE` through `paths.secret()`. |

## 7. Testing

| Command (from `<POC>`) | What it covers |
|---|---|
| `python -m pytest -q tests` (or `./airj test` from the repo root) | Full suite: unit, API, DSP, red team, prompt regression (200 contexts + tone scoring), 24 h selector simulation |
| `AIRJ_TEST_PG_URL=postgresql+psycopg://… pytest tests/test_models_postgres.py` | Migrations and Store on real Postgres (creates and drops its own database) |
| `AIRJ_TEST_REDIS_URL=redis://… pytest tests/test_worker.py` | Arq render queue round trip (needs `arq`) |
| `RUN_LLM_REGRESSION=1` / `=ollama` | Prompt regression against Claude or a local Ollama model |
| `python tools/soak.py --simulate 24` | 24 h of the station loop with a fake renderer and injected failures |
| `python tools/soak.py --render --hours 1` | 1 hour of air with the real rendering pipeline against a telnet stand-in |
| `python realtime/latency.py --real --llm ollama:llama3.2:1b` | Real-vendor voice-to-voice latency |
| `python tools/asr_bench.py --models tiny,base,small` | faster-whisper latency and WER/CER in EN and TA (needs `faster-whisper` and `edge-tts`) |
| `./ops/check_configs.sh` (`CHECKS=` subset) | Liquidsoap, Icecast, Prometheus, Alertmanager (rendered config and routes), nginx (web edge and CDN stand-in), compose, k8s ConfigMap sync, kustomize, kubeconform and WAF checks (18 pass, 1 skip by default) |

`tests/test_tools.py::LoadTestTests::test_concurrent_listeners_receive_audio` depends on timing and can fail on a busy Windows machine. Re-run it on its own before treating it as a regression.

Run reports (latency, soak, prompt regression, live-stack verification) are saved in `<POC>/docs/reports/`.

## 8. Conventions

- Keep `airj` (Bash) and `airj.ps1` (PowerShell) in step. On PowerShell 5.1, avoid quoted Go-template arguments to native executables.
- `docker-compose.yml` sets `name: ai-rj`. Never start it with `-p` or from tooling that picks its own project name.
- Optional dependencies (`arq`, `boto3`, `sentry-sdk`, `faster-whisper`, `spacy`) are imported lazily. The default local path must work without them, and tests skip cleanly when they are missing.
- Unapproved or failed content never airs. It degrades to music or a fallback clip, never to silence.
- Every admin action is written to the audit log with the operator name from the console sign-in.
- `.env.example` is a committed template: never put real keys or passwords in it. Real values go in `.env` (ignored by git) or in secrets (`NAME_FILE`, Vault).
