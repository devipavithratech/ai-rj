# START HERE — AI-RJ Station

An AI radio host that runs a 24×7 internet station: it picks songs, writes and speaks short
links between them, mixes the voice over the song intros, and streams everything. Three
long-running services (Icecast, Liquidsoap, the Python orchestrator) share one data folder.

## What's in this package

| Folder / file | Contents |
|---|---|
| `orchestrator/` | The Python code. `station.py` is the station loop. `rj_poc.py` holds the core script → voice → mix pipeline. Packages: `clock/` (YAML format clocks), `selector/` (rotation rules, rundown, similarity), `context/` (time, weather, news, trivia), `llm/` (Claude, Ollama, offline templates), `guardrails/` (moderation, blocklists, fact checks, escalation), `tts/` (voice engines and failover), `audio/` (FX, beds, QA, analysis), `segments/` (spoken segments and long-form shows), `programs/` (program/persona/voice registry), `models/` (database + Alembic), `playout/` (Liquidsoap client), `adk/` (multi-agent path) |
| `content/` | **Editable station content**: programs (who hosts when, in which voice), personas, voices, clocks, sponsors, consent records, trivia, topics, guardrail lists. Reloads live; also editable in the admin console |
| `api/` | FastAPI service: now-playing (SSE/WebSocket), listener requests and voice notes, admin API (review, safe mode, urgent inserts, content editor, analytics), `/metrics` |
| `web/` | React + Vite app (see `web/README.md`): listener player (`/`, an installable PWA) and the admin console (`/admin.html`). Built into the nginx `web` image; `./airj web` runs the dev server |
| `liquidsoap/`, `icecast/`, `docker-compose.yml` | Playout engine and stream server, and how to run the whole stack locally |
| `k8s/`, `ops/` | Kubernetes manifests; Prometheus/Grafana/Alertmanager config, cloud-init |
| `realtime/` | Live call-in pipeline scaffolding (Phase 4): sentence chunker, broadcast delay, live moderation, latency budget |
| `tools/` | Evaluation and test harnesses: TTS bake-off, LLM eval, demo clip, soak, load test, listening panel |
| `tests/` | Unit and integration tests (see below) |
| `data/` | Synthetic demo music, 20-track safe playlist, jingles, talk beds, promos, generic fallback clips |
| `docs/` | Persona bible, decision records (drafts needing sign-off), runbooks, architecture |
| `sample_output/` | Audio samples: a 170-second capture of the running stream, and the proof-of-concept output |

## Read in this order

| # | File | Read it for | When |
|---|---|---|---|
| 1 | [`README.md`](README.md) | What the system is, the architecture diagram, and what has been tested | Always, first (~5 min) |
| 2 | [`DEPLOYMENT.md`](DEPLOYMENT.md) | The step-by-step: local setup, verification, Kubernetes, troubleshooting | Always — this is the file you work through |
| 3 | [`orchestrator/adk/README.md`](orchestrator/adk/README.md) | The multi-agent path (Google ADK + MCP + RAG) | Only if you use `LLM=adk` |
| 4 | [`k8s/README.md`](k8s/README.md) | What each Kubernetes manifest does, and the apply order | When deploying to Kubernetes |

## Your first hour

**Prerequisites:** Docker + Docker Compose (or, without Docker, `ffmpeg espeak-ng icecast2 liquidsoap`).
No API keys are needed for the first run.

```bash
cp .env.example .env          # leave the API keys blank; set your own Icecast passwords
docker compose up --build     # no Docker? run ./scripts/run_local.sh instead
```

Then confirm it works:
1. `docker compose logs -f orchestrator` shows `queued rid=... link/plain/break ...` lines.
2. `http://localhost:8000/live.mp3` plays audio (the bundled demo library is synthetic music).
3. `docker compose exec orchestrator python3 probe.py http://icecast:8000/live.mp3 30` prints `PROBE OK`.

With no keys set it uses an offline template writer and a basic offline voice, so it sounds
robotic. That is expected; it proves the pipeline. Add `ANTHROPIC_API_KEY` for a real LLM, or
`LLM=adk` plus `GOOGLE_API_KEY` for the multi-agent path (both set in `.env`).

Then run the tests (no keys and no network needed; espeak-ng is only needed for two selftest cases):

```bash
python3 orchestrator/rj_poc.py selftest                 # core pipeline
cd tests && python3 -m unittest discover -p "test_*.py"  # everything (a few minutes; test_adk_integration is the slowest)
```

## Where things live

| To change... | Look in |
|---|---|
| Which program airs when, its host (persona) and voice, approval policy | `content/programs.yaml`, `content/personas/`, `content/voices.yaml` |
| What plays when (clock slots per daypart) | `content/clocks/*.yaml` (`schedule.yaml` maps days and times to clocks); `CLOCK_SOURCE=pattern` falls back to `CLOCK_PATTERN` |
| The long-form RJ segment format (e.g. 5 minutes after every song) | `show:` block in `content/programs.yaml`; rendering in `orchestrator/segments/show.py` |
| Music rotation rules (gaps, quotas, energy curve) | `orchestrator/selector/rules.py` (`SelectorConfig`) |
| How scripts are written | `orchestrator/rj_poc.py` (prompts per kind), `orchestrator/llm/` |
| What scripts may not say | `orchestrator/guardrails/`, `content/guardrails/*.yaml` |
| Voices, pronunciation, failover | `content/voices.yaml`, `content/lexicon/`, `orchestrator/tts/` |
| Sound processing, ducking, beds, audio QA | `orchestrator/rj_poc.py`, `orchestrator/audio/` |
| Sponsor reads and house promos (read verbatim) | `content/sponsors.yaml` |
| Adding your own music | `data/music/` (one `.flac` plus one `.json` per song), then `python orchestrator/ingest.py data/music --write` |
| Database schema and migrations | `orchestrator/models/` (`alembic upgrade head`) |
| The playout engine (queues, fallback, outputs) | `liquidsoap/station.liq` |
| Admin console / API | `web/src/admin/`, `api/` |
| Kubernetes deployment, monitoring | `k8s/`, `ops/` |

## Before going to production

- **Shared storage must be ReadWriteMany.** The orchestrator writes `/data` while Liquidsoap
  reads it. A default cloud disk class will not work (`DEPLOYMENT.md` §6.1).
- **Run exactly one orchestrator and one Liquidsoap.** This is a single-station design, not an
  elastically scaling one. Read `DEPLOYMENT.md` §7 before promising anyone an SLA.
- **Never commit secrets.** Only the `.example` files are meant to be in git.
- **Kubernetes has not been tried on a live cluster.** The manifests pass Kubernetes 1.31 schema
  validation only. Apply them to a staging namespace first and work through `DEPLOYMENT.md` §6.4.

## What has and has not been verified

| Verified | Not verified |
|---|---|
| The full station running against real Liquidsoap and Icecast (no Docker), with 0 silences on the live stream | `docker compose up --build` (Docker was unavailable where this was built) |
| The fallback when the orchestrator dies mid-broadcast | Any real LLM or Gemini response (no API keys were available; the failure fallback was tested) |
| All 62 tests | The Kubernetes manifests on a live cluster |

Details for each are in `README.md` and `DEPLOYMENT.md` §12. If something here contradicts the
code, the code and its tests win — please fix the doc.
