# Engineering Progress Tracker

**Project:** AI Radio Jockey (AI-RJ)
**Derived from:** `docs/tasks/engineering_task.md` (Task IDs are identical)
**Assessment date:** 2026-10-09 (third pass, after the step-1 engineering round in `docs/tasks/incomplete_tasks_analysis.md`); previous: 2026-10-08 second pass (after the gap-closing round), re-checked against each task's Acceptance Criteria in `engineering_task.md` (previous assessment: 2026-10-08, first pass)
**Evidence base:** commit `61ce510` (the 2026-10-09 work is in `b98f0b2`); full test run (pytest, 2026-10-09): 400 passed, 9 skipped (2026-10-08: 388 passed, 8 skipped) (5 Postgres tests need `AIRJ_TEST_PG_URL` and passed against a throwaway pgvector/pg16; real-LLM regression needs `RUN_LLM_REGRESSION`); `ops/check_configs.sh` 18 PASS / 1 SKIP (2026-10-09, current check set); clean full-stack Docker Compose run with live drills on 2026-10-08 (`<POC>/docs/reports/live_stack_verification_2026-10-08.md`); run reports in `<POC>/docs/reports/`.

## Status definitions

| Status | Meaning |
|---|---|
| **Not Started** | No evidence of implementation in the repository |
| **In Progress** | Implementation has started but is not yet usable |
| **Partially Implemented** | A working implementation exists but does not meet all of the task's details / acceptance criteria |
| **Completed** | Fully implemented and verifiable in the repository (code, config and/or tests) |

**Path shorthand:** `<POC>` = `ai-rj-poc-implementation-assets/architecture/station-orchestrator-poc/ai_rj_station`. "Completed" means every Acceptance Criterion of the task is met and verifiable at PoC scope; a missing criterion (length targets, a required metric/field, a re-verification after changes) keeps a task at Partially Implemented. Tasks whose deliverable is a decision, a sign-off, a real-world run (24 h / 72 h / 5k listeners), or infrastructure that has not yet been verified end-to-end stay **Partially Implemented** even when the code or tooling is done. The full compose stack ran cleanly end-to-end on the dev machine on 2026-10-08 and `ops/check_configs.sh` passes (k8s manifests validated with kustomize/kubeconform); the k8s manifests have not been applied to a cluster.

## Summary

| Phase / Section | Total | Completed | Partially Implemented | In Progress | Not Started |
|---|---|---|---|---|---|
| Prerequisites | 4 | 4 | 0 | 0 | 0 |
| Phase 0 | 7 | 0 | 7 | 0 | 0 |
| Phase 1 | 30 | 29 | 1 | 0 | 0 |
| Phase 2 | 19 | 15 | 4 | 0 | 0 |
| Phase 3 | 7 | 5 | 2 | 0 | 0 |
| Phase 4 | 11 | 6 | 5 | 0 | 0 |
| Phase 5 | 17 | 6 | 11 | 0 | 0 |
| Legal | 5 | 3 | 2 | 0 | 0 |
| Integration | 5 | 3 | 2 | 0 | 0 |
| Testing | 9 | 5 | 4 | 0 | 0 |
| Deployment | 4 | 2 | 2 | 0 | 0 |
| Final Validation | 2 | 0 | 2 | 0 | 0 |
| **All tasks** | **120** | **78** | **42** | **0** | **0** |

Previous assessments: 2026-10-08 second pass had 74 Completed and 46 Partially Implemented; 2026-10-08 first pass and 2026-10-07 had 47 Completed, 72 Partially Implemented and 1 Not Started; 2026-10-06 had 13 Completed, 46 Partially Implemented and 61 Not Started.

## Changes since the second 2026-10-08 assessment (2026-10-09)

**4 tasks moved to Completed: ENG-061, ENG-066, ENG-105, ENG-140.** Progress on ENG-063, 064, 091, 098 and 102 (still Partially Implemented). Details are in each row; the reasons for every remaining gap are in `docs/tasks/incomplete_tasks_analysis.md`.

- **ENG-061:** A/B persona versions (API, admin panel, tests) verified; API answered on the live stack.
- **ENG-066:** default on-air loudness target raised to -15 LUFS; live silence drill re-run: -15.9 LUFS through the drill window.
- **ENG-105:** LLM tokens per model (Claude and Ollama replies) and estimated Icecast bandwidth recorded in `usage_events` and shown in the Analytics tab.
- **ENG-140:** nine services healthy from `./airj start`; repeated starts no longer recreate containers (Docker provenance timestamps; `BUILDX_NO_DEFAULT_ATTESTATIONS=1` in `airj`/`airj.ps1`, new `.dockerignore`).
- **ENG-098:** the station now publishes rendered segments to S3/MinIO before queuing them (approved `station.py` change); checked against a real MinIO.
- **ENG-091:** HLS `persist_at`: media sequence continues across Liquidsoap restarts with a discontinuity (verified live).
- **ENG-102:** paid sponsor reads carry a spoken "Sponsored by" label and `sponsored` metadata.
- **ENG-063 / 064:** LLM/TTS latency and error-rate metrics exported; `SilenceOnStream` now has its metric from the listener probe.
- **ENG-100:** CAPTCHA can be required (`REQUIRE_CAPTCHA=1`, fails closed); compose pass-through still missing.
- **Docs:** `DEVELOPER_GUIDE.md` and `USER_GUIDE.md` updated for all of the above (ENG-143).

## Changes since the first 2026-10-08 assessment

**27 tasks moved to Completed; ENG-095 moved from Not Started to Partially Implemented.**

- **Completed:** ENG-001, 002, 003, 020, 036, 037, 038, 039, 045, 051, 055, 056, 058, 059, 072, 074, 083, 084, 085, 093, 096, 097, 101, 103, 120, 132, 133. ENG-130 stays Completed with the new count.
- **Not Started → Partially Implemented:** ENG-095.

What was built and verified:

- **Data layer:**
  - Migration 0002: JSONB and `genre` TEXT[] with a GIN index on Postgres, plus `track_embeddings` (pgvector) and `listen_sessions`.
  - Alembic now runs on start.
  - Selector separation history reads `play_log`.
  - The `llm_model`, `tts_voice` and `ssml` audit columns are filled.
  - Point-in-time restore: WAL archiving, `pg_basebackup`, `restore.sh --target-time`, with a real drill in compose.
  - Optional Arq render worker.
  - Storage abstraction for S3/MinIO.
  - Optional Vault secret source.
- **Station:**
  - Back-announce voiced over the previous song's outro, held to 5–10 s.
  - Promos played from a produced pool and logged as `ad`.
  - Length rules: weather 20–40 s, dedication 15–30 s, news 45–90 s.
  - News at exactly :00 and :30.
  - Audio QA now blocks failing segments from air, and ducking under music beds is checked.
  - Rendered-voice cache and voice tiers.
  - `MUTE_RJ` switch.
  - A restarted orchestrator adopts Liquidsoap's existing queue.
  - Safe mode and Mute RJ remove queued talk (`airj.remove`).
- **API / web:**
  - Mute RJ, Emergency jingle and Dump/Re-arm controls.
  - Library upload and a drag-and-drop clock editor.
  - Voice-note recorder in the player.
  - Listening-session analytics.
  - Album art.
  - `moderation_reject_rate` metric.
  - Optional Sentry.
  - `.pls`/`.m3u`/`.xspf` playlists.
  - Browser-tested in headless Chrome (20/20 checks).
- **Realtime / tools / ops:**
  - Edge-tts streaming at 193 ms p50 to first audio.
  - Real-vendor latency bench.
  - Tone scoring.
  - `soak.py --render`: 1 hour of air, 0 underruns, 0 QA failures.
  - Distribution kit and optional Icecast directory (YP) listing.
  - ModSecurity/CRS WAF overlay.
  - `ops/check_configs.sh` rewritten: 20 PASS.
  - Folder READMEs.
- **Live stack (2026-10-08):**
  - Clean `./airj start`.
  - AI items aired on Liquidsoap 2.2.4, MP3, AAC and HLS streams checked, and now-playing SSE checked.
  - Every admin control used on the real Liquidsoap.
  - Harbor live input and dump.
  - Silence drill.
  - Standby failover in about 2 s.
  - Kill drills of every service with recovery times recorded.
  - Two Prometheus alerts fired and reached Alertmanager.
  - Six bugs found during these runs were fixed.
- **Docs:**
  - New `docs/developer-guide/DEVELOPER_GUIDE.md`.
  - `SETUP.md` and `USER_GUIDE.md` updated.
  - `<POC>/docs/distribution.md` added.
  - Vault steps added to the secret-rotation runbook.

What kept the 46 tasks at Partially Implemented after the second 2026-10-08 pass (the 2026-10-09 update above closed the small code gaps; 42 remain, see `docs/tasks/incomplete_tasks_analysis.md`):

- **Sign-offs and decisions:** Phase 0, ENG-076, ENG-110, ENG-112, ENG-150 and ENG-151.
- **Long or large real-world runs:** 24 h (ENG-049), 72 h (ENG-068, ENG-135), 5k listeners (ENG-106, ENG-136) and the weekly listening panel (ENG-137).
- **Missing external infrastructure:** CDN, public host and directory listing, VM, k8s cluster, mobile devices, SIP and ASR vendors, a production Vault.
- **Real LLM:** latency and regression need a fast hosted LLM; the local Ollama model was too slow and too inaccurate.
- **Small code gaps:**
  - A/B persona selection (ENG-061).
  - LLM-token and bandwidth figures in the usage view (ENG-105).
  - Loudness under -20 LUFS during the silence drill (ENG-066).
  - Rendered segments are not yet published to object storage (ENG-098). That `station.py` edit was refused by the agent permission check and needs approval.
  - All four closed on 2026-10-09 (ENG-098 stays Partially Implemented until the full station runs on S3/MinIO).

## Progress table

| Task ID | Phase | Module / Feature | Task | Status | Notes / Current Progress |
|---|---|---|---|---|---|
| ENG-001 | Prerequisites | Setup | Repository layout scaffold | Completed | AC met: all Plan §17 folders exist and orchestrator sub-packages match (`clock/ selector/ context/ llm/ guardrails/ tts/ audio/ playout/ models/`, plus `segments/ programs/`). Placeholder READMEs added in `api/`, `ops/`, `content/` (2026-10-08); `web/`, `mobile/`, `realtime/`, `docs/`, `tools/` already had one |
| ENG-002 | Prerequisites | Setup / Infrastructure | Base toolchain and container images | Completed | Orchestrator, API and web Dockerfiles, Liquidsoap pinned 2.2.4, Icecast image, Postgres image now `pgvector/pgvector:pg16`. Loudness via ffmpeg ebur128; librosa optional. Clean full-stack `./airj start` on 2026-10-08: every core image built and every service up (`docs/reports/live_stack_verification_2026-10-08.md`) |
| ENG-003 | Prerequisites | Database / Queue | PostgreSQL 16 + Redis 7, Celery/Arq, Alembic | Completed | SQLAlchemy 2.0 models + `Store` (SQLite or Postgres). Alembic `0001_initial` + `0002_pg_types_embeddings_sessions`; the Store runs `alembic upgrade head` on start under an advisory lock (stamps a `create_all` database first). Optional Arq render worker `orchestrator/worker.py` (`RENDER_MODE=inline|queue`, compose profile `worker`, inline fallback), round trip verified against real Redis + Arq. Orchestrator ran against Postgres in the live stack on 2026-10-08 (segments and play_log rows written). Queue mode not run inside the live stack |
| ENG-004 | Prerequisites | Configuration | Configuration and environment variables | Completed | `.env.example` covers every service; `Config.from_env()`; `paths.secret()` reads `NAME_FILE` secrets; Liquidsoap reads env via `environment.get` |
| ENG-010 | Phase 0 | Persona | Persona Bible | Partially Implemented | `docs/persona_bible.md` + machine-readable `content/personas/rj_nila.yaml`, `rj_arjun.yaml` (all template fields) feeding the system prompt (`programs/registry.py: Persona.system_prompt`). Awaiting program-head/client sign-off |
| ENG-011 | Phase 0 | Product decision | Language, station name, target audience | Partially Implemented | Draft `docs/decisions/ADR-0001-language-station-audience.md` with options for the client; language is per program in `content/programs.yaml`. Not signed off |
| ENG-012 | Phase 0 | Licensing | Music source and licensing route | Partially Implemented | Draft `docs/decisions/ADR-0002-music-source-licensing.md`; licence fields + `require_licence` selector rule + ingest licence flagging exist. No route chosen |
| ENG-013 | Phase 0 | TTS | TTS bake-off | Partially Implemented | `tools/tts_bakeoff.py` + 20-script config (EN/TA/Tanglish) + blind sheet; ran with edge-tts. No human ratings recorded |
| ENG-014 | Phase 0 | AI / LLM | LLM selection and multilingual evaluation | Partially Implemented | `tools/llm_eval.py` (template / Claude / Ollama adapters, guardrail pass rate, latency, A/B sheet). Real run of a local model recorded: Ollama llama3 8B passed fact checks in 4 of 20 contexts (`docs/reports/prompt_regression_ollama_llama3.json`). Claude not run (no API credit); no selection made |
| ENG-015 | Phase 0 | Metrics | Success metrics definition | Partially Implemented | Draft `docs/decisions/success-metrics.md` (definitions + where each is measured). Not signed off |
| ENG-016 | Phase 0 | Milestone | Phase 0 exit: 10-minute demo clip | Partially Implemented | `tools/make_demo_clip.py` rendered a real 10.2-minute clip (template LLM + edge-tts). Not with the selected engines; not approved |
| ENG-020 | Phase 1 | Database | PostgreSQL schema and models | Completed | All four plan tables plus `moderation_events, escalations, analytics_samples, audit_log, consent_records, usage_events, schedule, track_embeddings, listen_sessions`. Migration 0002: on Postgres `genre` is TEXT[] with a GIN index and every `*_json` column is JSONB (data-preserving, downgrade restores text); SQLite keeps TEXT. `compare_metadata` empty on SQLite and on real Postgres 16 (`tests/test_models_postgres.py`, `AIRJ_TEST_PG_URL`); migrated in place on the compose volume |
| ENG-021 | Phase 1 | Music library | Track ingest and analysis pipeline | Completed | `orchestrator/ingest.py` + `audio/analysis.py`: duration, LUFS, BPM (±0.5 on demo), energy, intro (±7 ms on demo)/outro detection, MusicBrainz lookup (1 req/s), licence flagging, Store upsert. Ran on `data/music`. No vocal-activity detection |
| ENG-022 | Phase 1 | Clock | Format clock (YAML) loader and daypart mapping | Completed | `clock/format_clock.py` + `content/clocks/*.yaml` (`schedule.yaml` dayparts, A/B/C categories, jingle/station_id/promo/news/trivia/weather/dedication/back_announce/disclosure/show slots, conditional `when:` slots). Wired in `station.make_clock` (`CLOCK_SOURCE`) |
| ENG-023 | Phase 1 | Selector | Selector hard constraints | Completed | `selector/rules.py` `RuleSelector`: song ≥ 4 h / artist ≥ 60 min on air time, language quota, explicit by daypart, licence present/not expired, relaxation ladder; 24 h simulation test. Used by `create_station` |
| ENG-024 | Phase 1 | Selector | Soft scoring and energy curve | Completed | Freshness, energy curve per daypart, BPM-jump penalty, popularity, mood, duration fit, top-K weighted pick (`tests/test_clock_selector.py`) |
| ENG-025 | Phase 1 | Context | Context Builder | Completed | `context/builder.py`: prev/next track, structured weather (`weather_info`: temp_c, condition, rain_chance), news, trivia, dedication, program/persona, `must_mention`, `allowed_facts` |
| ENG-026 | Phase 1 | AI / LLM | LLM provider adapters with structured JSON output | Completed | `rj_poc.AnthropicLLM` uses `output_config.format` JSON schema (`SCRIPT_SCHEMA` incl. `pace`, `pauses_after_ms`), default `claude-opus-5-5`, server-side fallbacks, refusal handling; `llm/ollama.py`; `AdkLLM`; `llm/template.py`. Live API not called here (mocked client test) |
| ENG-027 | Phase 1 | AI / LLM | Persona system prompt | Completed | System prompt generated from the persona file per program + language (`Persona.system_prompt`), injected by `llm/factory.PersonaLLM` |
| ENG-028 | Phase 1 | AI / LLM | Generation loop: regenerate (max 3) and template fallback | Completed | `generate_script()` with pluggable checker/fallback; political hits skip retries to the neutral template |
| ENG-029 | Phase 1 | Audio / AI | Word-budget calculation | Completed | `word_budget()` for intros; `segments/spoken.budget()` from target seconds × per-voice words/second |
| ENG-030 | Phase 1 | AI / LLM | Anti-repetition | Completed | `guardrails/repetition.py`: 3-gram similarity > 0.6 vs last 50 lines + catchphrase cooldown (station + persona phrases); seeded from the Store on restart (`Guard.seed`) |
| ENG-031 | Phase 1 | TTS | TTSEngine abstraction and vendor failover | Completed | `tts/base.py` ABC + edge/espeak/azure/piper/elevenlabs; `tts/router.py` failover chain per voice profile, voice tiers (`tts/tiers.py`) and a rendered-voice cache (`tts/cache.py`); generic fallback clips in `data/fallback/`. True streaming for edge-tts in `realtime/tts_stream.py` (ENG-083) |
| ENG-032 | Phase 1 | TTS | SSML builder and pronunciation lexicon | Completed | `tts/ssml.py` (`<prosody>/<break>/<sub>/<phoneme>/<emphasis>`, express-as) + `content/lexicon/default.yaml` + persona pronunciations. SSML text is stored on the segment row (`segments.ssml`) |
| ENG-033 | Phase 1 | TTS | Prosody variety and micro-variation | Completed | `tts/prosody.py` emotion/pace presets, ±3 % rate, ±15 % pause jitter; LLM `emotion/pace/pauses_after_ms` passed through (`rj.prosody_of`) |
| ENG-034 | Phase 1 | Audio | Voice post-processing chain | Completed | `rj.voice_fx` now includes ffmpeg `deesser`; `audio/fx.voice_chain` adds edge-silence trim |
| ENG-035 | Phase 1 | Audio | Talk-over ducking mixer | Completed | Unchanged `duck_mix()`/`fit_voice()`/`verify()`; limiter headroom raised (0.89) for true-peak ≤ -1 dBTP |
| ENG-036 | Phase 1 | Segments | Back-announce segment | Completed | `segments/back_announce.py`: the slot renders a copy of the previous song with a 5–10 s line (prev + next song, next song reserved) ducked over its outro, never before `outro_ms`; QA rejects an out-of-range or misplaced line. Tracks with outro < 2.5 s fall back to a standalone 5–10 s item. Note: the synthetic demo library has ~0.3 s outros, so the demo station uses the fallback |
| ENG-037 | Phase 1 | Segments | Station ID / jingles and house promos | Completed | Station IDs use produced stingers (voice-free stingers + a 3–8 s voiced ID). `promo` slot plays produced files from `data/promos/<pool>/` (default `house_promos`, least-recently-played rotation, no back-to-back repeats); paid sponsor reads keep their hourly cap; voiced house read only when the pool is empty. play_log kind `jingle` / `ad`. Promos aired 23 times in the 1-hour render run |
| ENG-038 | Phase 1 | Playout | Liquidsoap playout script | Completed | Liquidsoap 2.2.4 runs the current `station.liq` in the live stack (2026-10-08): pushed AI items log `ON AIR` and air in order, safe playlist covers an empty queue. New `airj.remove` (safe mode / mute RJ clears queued talk) and atomic HLS writes. `ops/check_configs.sh`: 20 PASS, 1 SKIP (secrets overlay) (`docs/reports/live_stack_verification_2026-10-08.md`) |
| ENG-039 | Phase 1 | Streaming | Icecast streaming server | Completed | Icecast `entrypoint.sh`/`icecast.xml.tmpl` (fallback mount for standby, max clients, optional YP listing). Live: 120 s capture of `/live.mp3` at -19.4 LUFS with no silence ≥ 2 s; titles and listener counts on the status page; standby fallback mount drilled (ENG-097) (`docs/reports/live_stack_verification_2026-10-08.md`) |
| ENG-040 | Phase 1 | Playout | Liquidsoap client: push with metadata | Completed | `playout/__init__.py` push (+ `queue=` for the urgent queue), `skip()`, start/end hooks |
| ENG-041 | Phase 1 | Orchestrator | Look-ahead buffer tracking and programming loop | Completed | Buffer accounting now includes held-for-review slots; tests in `test_station.py`, `test_station_programs.py` |
| ENG-042 | Phase 1 | Safety | Safe-mode kill switch | Completed | `SAFE_MODE` file via `POST /api/admin/safe-mode` and the admin console (audited); Liquidsoap `airj.safe_mode` telnet command |
| ENG-043 | Phase 1 | Frontend | Minimal web player | Completed | `web/player.html` kept (redirects to the full player) |
| ENG-044 | Phase 1 | Content | Safe playlist content (20 songs) | Completed | `data/safe/` has 20 tracks (18 synthetic fillers at -16 LUFS added by `scripts/make_station_assets.py`); Liquidsoap plays them randomized |
| ENG-045 | Phase 1 | Database / Audit | Segment and play logging (audit) | Completed | Every spoken item gets a `segments` row (context, script, moderation verdict, QA, `llm_model`, `tts_voice`, `ssml`, audited status lifecycle); `play_log` start/end from on-air events (promos as `ad`). Selector separation history reads `play_log` (`Store.recent_tracks`), falling back to the schedule log only when play_log is empty. A restarted orchestrator adopts Liquidsoap's existing queue and logs items that aired while it was down |
| ENG-046 | Phase 1 | Storage | Rendered-segment storage | Completed | Janitor also protects files held for review |
| ENG-047 | Phase 1 | Orchestrator | Rundown Builder | Completed | `selector/rundown.py` dry-run 30-minute rundown in `status.json` (`rundown`) and `GET /api/admin/clocks` next slots |
| ENG-048 | Phase 1 | Integration | Thin vertical slice | Completed | Plus an end-to-end smoke run of the full station (real TTS, YAML clock, programs) against a telnet stand-in |
| ENG-049 | Phase 1 | Milestone | Phase 1 exit: 24-hour unattended run | Partially Implemented | `tools/soak.py --simulate 24` passes (5 % injected failures, zero underruns); 1-hour real-render run with zero underruns (ENG-133); live stack ran and survived kill drills. No 24-hour unattended run on Liquidsoap/Icecast yet |
| ENG-050 | Phase 2 | Guardrails | Input sanitisation and prompt-injection defence | Completed | `guardrails/sanitize.py`: injection sentences/role tags stripped, emails/addresses/PIN/Aadhaar scrubbed, NFKC/zero-width/homoglyph normalisation; used by `rj_poc.sanitize_listener_text` |
| ENG-051 | Phase 2 | Guardrails | Moderation classifier (both sides) | Completed | `guardrails/moderation.py` heuristic (per-category scores) + optional `AnthropicModerator`; listener side at intake and air time, script side in the checker; verdicts stored (`moderation_events`); red-team suite blocks each category. `/metrics` exports `moderation_reject_rate{side,window}` plus check and flag counts by category |
| ENG-052 | Phase 2 | Guardrails | Blocklist / allowlist | Completed | `content/guardrails/blocklist.{en,ta,hi}.yaml` (native + transliterated), `politicians.yaml`, `allowlist.yaml`; politics → neutral template |
| ENG-053 | Phase 2 | Guardrails | Fact check vs context | Completed | AC met: invented numbers (digits + spelled), unknown named entities and fake `used_facts` are rejected; 200-context golden set + mutation tests (`tests/test_prompt_regression.py`). Entity check is heuristic (spaCy pluggable via `RJ_NER=spacy`) |
| ENG-054 | Phase 2 | Guardrails | Human-in-the-loop script review | Completed | `approval: required` programs hold slots in `pending_review`; approve/reject/edit (re-voiced verbatim)/regenerate-with-feedback; unapproved content becomes music when the buffer runs low (`tests/test_station_programs.py`) |
| ENG-055 | Phase 2 | Segments | Time and weather segment | Completed | `weather_time` slot states air time + API weather (temp, condition, rain chance); no weather stated when the API fails. Length held to 20–40 s (`segments/spoken.py` `LENGTH_RULES`: budget to mid-range, regenerate/trim if long, extend with context-only sentences or bed if short, QA rejects anything still out of range) |
| ENG-056 | Phase 2 | Segments | News brief segment | Completed | `context/news.py` RSS/Atom, 3–5 attributed headlines (summaries paraphrased, never quoted), moderation/fact-checked, music bed, 45–90 s. Hard-timed slot at exactly :00/:30 (`schedule.yaml` `timed:`), the gap before it filled with fitted music; test shows the brief starting at 08:00:00. Disabled by default for FM compliance; not tested against a live feed |
| ENG-057 | Phase 2 | Segments | Trivia / "On this day" segment | Completed | `context/trivia.py` + `content/trivia/trivia.yaml` (on-this-day by MM-DD, general, track facts, cooldown) |
| ENG-058 | Phase 2 | Backend / API | FastAPI backend | Completed | `api/` FastAPI with OpenAPI `/docs`, admin auth on every admin route, 49 API tests. Now-playing, requests, safe mode, mute RJ, skip, emergency jingle, dump/re-arm, urgent announcement, review, library (with upload), clocks (validate/save), content/persona editing, analytics, `/ws/nowplaying`, playlists, album art. Exercised against the real Liquidsoap on 2026-10-08 |
| ENG-059 | Phase 2 | Frontend / Admin | Admin: Live monitor and Controls | Completed | Admin **Live** tab: buffer, now playing, queue, KPIs, Safe mode, **Mute RJ**, Skip, **Emergency jingle**, urgent insert, live-input **Dump**/**Re-arm**. Each control verified on the real Liquidsoap (2026-10-08) and in headless Chrome against the API (`docs/reports/live_stack_verification_2026-10-08.md`) |
| ENG-060 | Phase 2 | Frontend / Admin | Admin: Script review screen | Completed | Play audio, approve, edit, reject, regenerate; orchestrator side implemented |
| ENG-061 | Phase 2 | Frontend / Admin | Admin: Library, Clock editor, Persona editor | Completed | Content tab: validated YAML editor with history/backup for clocks, personas, programs, voices. Library & clocks tab: **Upload tracks** (multipart, licence fields, background analysis, `Analysis` status column) and a drag-and-drop **Clock editor**; both browser-tested. **A/B persona versions** (2026-10-09): `persona_ab` / `persona_version` per program in `programs.yaml`, deterministic split per script (`registry.persona_version_for`), version recorded in `context_json.program.persona_version`; `api/admin_personas.py` (create version, pin, split, A/B stats) and the admin **Persona versions** panel (`PersonaVersions.jsx`). `tests/test_persona_versions.py` passes; API answered on the live stack. The panel compiles in the Vite build but was not clicked through in a browser |
| ENG-062 | Phase 2 | Frontend / Admin | Admin: Requests moderation queue | Completed | Requests queue with moderation flags, escalation chips, approve/reject/edit |
| ENG-063 | Phase 2 | Observability | Metrics, dashboards, logs, error tracking | Partially Implemented | `/metrics` (buffer, errors, fallbacks, segments, requests, listeners, cost, moderation rate, queue losses) plus, since 2026-10-09, the plan's `llm_latency_p95`, `llm_error_rate`, `tts_latency_p95`, `tts_error_rate` (`orchestrator/call_stats.py`, live on the stack: TTS p95 9.1 s with edge-tts). Prometheus scraped 7/7 targets live; Grafana dashboard and Loki/promtail provisioned; optional Sentry in API, orchestrator and web (`SENTRY_DSN`, `SENTRY_DSN_WEB`). Not verified: Grafana panels, Loki search, a real Sentry DSN |
| ENG-064 | Phase 2 | Observability | Alert rules | Partially Implemented | 20 Prometheus rules + Alertmanager routing (critical → on-call pager, warning → team chat; receiver secrets rendered by `ops/alertmanager/entrypoint.sh`, checked by amtool). Staged live: `OrchestratorStale` and `EmergencyJingleOnAir` fired and reached Alertmanager. `SilenceOnStream` reads `silence_seconds_on_stream`, which the listener probe now pushes (`ops/probe/probe_push.py`). Other rules not fired in a staged test; no real paging account configured |
| ENG-065 | Phase 2 | Observability | External listener probe | Partially Implemented | Probe pushes to Pushgateway (compose service + k8s CronJob, `ops/probe_push.py`); still runs on the station's own host/cluster (off-host procedure documented) |
| ENG-066 | Phase 2 | Playout | Silence detection, emergency jingle, audio hardening | Completed | `station.liq`: blank detection → emergency rotation, normalize (target `LOUDNESS_TARGET_LUFS`, default raised to -15, the middle of the AC window) / compress / limiter. Re-drilled live on 2026-10-09 (30 s silence pushed to the urgent queue, 150 s listener capture of `/live.mp3`): 6.4 s of silence, then the emergency rotation took over and handed back; integrated loudness -15.9 LUFS over the whole capture and over the drill window, true peak -1.1 dBFS (AC -20 to -12 LUFS). The alert reached Alertmanager in the 2026-10-08 drill |
| ENG-067 | Phase 2 | Reliability | Health checks and auto-restart | Completed | Unchanged; API healthcheck `/api/health` added |
| ENG-068 | Phase 2 | Milestone | Phase 2 exit: 72-hour soak + red-team | Partially Implemented | Red-team suite passes (93 cases); 72-hour soak harness ready but not run |
| ENG-070 | Phase 3 | Listener interaction | Request/dedication intake channels | Completed | AC met for implemented channels: web form (`POST /api/requests`), voice notes and Telegram webhook each create a `pending` row; rate limiting + honeypot, optional Turnstile CAPTCHA (`tests/test_api.py`). WhatsApp not built (plan lists it as an alternative) |
| ENG-071 | Phase 3 | Listener interaction | Request processing pipeline | Completed | Store-backed requests, re-screened at air time, song requests fuzzy-matched to the catalogue (`library.match_track`), status → aired on play |
| ENG-072 | Phase 3 | Segments | Dedication segment | Completed | `dedication` slot skipped when no approved requests; names/messages sanitised and quoted; also `listener_corner` block in shows. Length held to 15–30 s by `LENGTH_RULES` |
| ENG-073 | Phase 3 | ASR | Voice notes with ASR | Partially Implemented | Player voice-note recorder (MediaRecorder, 2–20 s, preview, consent, browser-tested with a fake microphone) → upload/storage/consent + moderator transcript. AC gap: automatic ASR only with faster-whisper (not installed/tested). `tools/asr_bench.py` (faster-whisper latency + WER/CER, EN/TA) added 2026-10-09, not yet run |
| ENG-074 | Phase 3 | Analytics | Listener analytics | Completed | Icecast poller → `analytics_samples` (current/peak/avg listeners, listener-hours) + player session beacons (`POST /api/listen/events`, no PII, off under DNT/GPC) → `listen_sessions` (session length, skip/pause counts, client). Analytics tab shows all of them plus top requests for a selectable period |
| ENG-075 | Phase 3 | Safety | Sensitive message escalation | Completed | `guardrails/escalation.py` (en/ta/hi) at intake and air time → `escalations` + webhook; approval blocked until resolved; escalations screen |
| ENG-076 | Phase 3 | Milestone | Phase 3 exit criteria | Partially Implemented | Checklist in `docs/decisions/phase-exit-checklists.md`; not signed off |
| ENG-077 | Phase 4 | Segments | Long-form show segment | Completed | `segments/show.py`: ordered timed blocks (back-announce, topic, listener corner, local info, sponsor, trivia, tease), music bed, time fitting (±1.5 s tested), hour alignment, next song reserved so the tease is accurate; `talk_hour` program = 6 × (song + 5-min segment) |
| ENG-080 | Phase 4 | Realtime | WebRTC voice-agent scaffolding | Partially Implemented | `realtime/session.py` CallSession (turn-taking, barge-in) tested with fakes; `realtime/livekit_agent.py` never run |
| ENG-081 | Phase 4 | Realtime / ASR | Streaming ASR | Partially Implemented | Protocol + EnergyVAD tested; faster-whisper/Deepgram adapters untested; `tools/asr_bench.py` added 2026-10-09 to measure faster-whisper in real time, not yet run |
| ENG-082 | Phase 4 | Realtime / LLM | Streaming LLM and sentence chunker | Partially Implemented | `realtime/chunker.py` (abbreviations, decimals, Indic danda) + Anthropic and Ollama streaming adapters. Real run (Ollama llama3.2:1b, 10 turns): first token p50 964 ms / p95 5606 ms, over budget on this laptop; within budget with the template writer (`docs/reports/latency_real_*`) |
| ENG-083 | Phase 4 | Realtime / TTS | Streaming TTS | Completed | `realtime/tts_stream.py`: edge-tts audio streamed through an ffmpeg pipe into 20 ms PCM frames, kept-open connection, synth-then-chunk fallback. Measured on real edge-tts (15 sentences each): first audio p50/p95 193/211 ms (EN), 232/277 ms (TA) |
| ENG-084 | Phase 4 | Playout | Liquidsoap harbor input / live source | Completed | Harbor `/live` (port 8005) with top priority in `station.liq`. Live: a test tone took over 19 s after connecting (12 s harbor buffer + 7 s delay) and the station returned to the queue 19 s after it ended |
| ENG-085 | Phase 4 | Realtime / Safety | Broadcast delay and dump button | Completed | `realtime/delay.py` DelayLine + dump (tested); Liquidsoap `buffer()` delay + `airj.dump`/`airj.rearm`; admin **Dump** (confirm) / **Re-arm** buttons. Live: dump cut the delayed audio immediately and it stayed off until re-arm |
| ENG-086 | Phase 4 | Realtime | Phone-in via SIP | Partially Implemented | Config templates only (`realtime/sip/`) |
| ENG-087 | Phase 4 | Realtime / Safety | Live moderation | Completed | `realtime/moderation.py` on caller text and each RJ chunk before TTS, using guardrails |
| ENG-088 | Phase 4 | Realtime / Compliance | Spoken consent capture | Completed | `realtime/consent.py` state machine (en/ta/hi), stored record + audio ref, air gating |
| ENG-089 | Phase 4 | Milestone | Latency budget validation and Phase 4 exit | Partially Implemented | `realtime/latency.py --real`: real edge-tts + Ollama run recorded (voice-to-voice p50 2034 ms / p95 6682 ms with llama3.2:1b; 840/1109 ms with the template writer). ASR simulated (no vendor); Claude not run. AC (< 2 s with real vendors) not met |
| ENG-090 | Phase 5 | Streaming | HE-AAC output | Partially Implemented | AAC-LC ~64 kbps `/live.aac` mount verified live (ffprobe). HE-AAC needs an fdk-aac image (documented); not tested on mobile |
| ENG-091 | Phase 5 | Streaming / CDN | HLS packager and CDN | Partially Implemented | `output.file.hls` (atomic writes) → nginx `/hls/live.m3u8`: segments play via the web edge and kept advancing through an Icecast crash (live, 2026-10-08). Since 2026-10-09 `persist_at` keeps the HLS state across Liquidsoap restarts: verified live, the media sequence continued (24 → 27) with `#EXT-X-DISCONTINUITY-SEQUENCE:1` instead of restarting at 0; the state file is not served (404). CDN stand-in config `ops/cdn/nginx.conf` (compose profile `cdn`, `nginx -t` passes). Gap: no real CDN |
| ENG-092 | Phase 5 | Frontend | Full listener web player | Partially Implemented | `web/` React + Vite player: hls.js + MP3 fallback, Media Session (with artwork), SSE now-playing, RJ indicator, album art (`/api/art/{id}`: local/embedded/Cover Art Archive/placeholder), history, request form, voice recorder, share, disclosure. Tested in headless desktop Chrome; not tested on mobile browsers |
| ENG-093 | Phase 5 | Backend / Streaming | Now-playing metadata push | Completed | Liquidsoap on-air POST → API → SSE/WebSocket (+ Redis). Live: POSTs return 200 and SSE delivered 8 item changes in 120 s, including RJ items with `rj_kind`. Live/emergency items still have blank titles |
| ENG-094 | Phase 5 | Mobile | Mobile apps | Partially Implemented | Installable PWA (manifest + shell service worker); no native apps (`mobile/README.md`) |
| ENG-095 | Phase 5 | Distribution | Third-party distribution | Partially Implemented | `tools/distribution.py` (.pls/.m3u/.xspf, radio-browser.info payload + guarded submit, TuneIn/Radio Garden/Alexa checklist, stream probe), API routes `/listen.pls|m3u|xspf` and `directory` in `/api/station`, optional Icecast YP listing (`ICECAST_YP=1`), `docs/distribution.md`. Not yet listed on a platform (needs a public HTTPS host) |
| ENG-096 | Phase 5 | Infrastructure | Separate containers/hosts and shared storage | Completed | Every component its own container/Deployment on shared storage. Live: killing and restarting the orchestrator did not interrupt Liquidsoap (247 s continuous listener capture across orchestrator/API/Redis/Postgres kills); the restarted orchestrator adopts the existing queue. Not verified on separate hosts |
| ENG-097 | Phase 5 | Infrastructure | Active/standby playout (HA) | Completed | Standby Liquidsoap (`--profile ha`) + Icecast fallback mount. Live drill: killing the primary moved listeners to the standby within the 2 s poll, no gap in a 100 s capture (AC < 30 s). Standby plays safe music, not the AI queue |
| ENG-098 | Phase 5 | Storage | Object storage (S3/MinIO) | Partially Implemented | `orchestrator/storage.py` (local default; S3/MinIO via boto3 with a local cache), ingest `--upload`, `scan_library_storage()` in the station. Since 2026-10-09 the station publishes every rendered segment before it is queued (`Station._publish`: upload, push the cached copy, object key on the item; an upload failure is logged and the local file is pushed, never blocking air), the janitor caps the cache (`STORAGE_CACHE_MAX_MB`, queued files never evicted), and `status.json` reports `storage` counts. Tested with a stub client (`tests/test_storage.py`) and against a real MinIO server (publish, cached push, cold-cache download, prune keeps queued files). Gap: the full station has not run with `STORAGE_BACKEND=s3` (`--profile storage`) |
| ENG-099 | Phase 5 | Security | Secrets management | Partially Implemented | `*_FILE` secrets everywhere; `paths.secret()` reads Vault KV v2 when `VAULT_ADDR` is set (`orchestrator/vault_secrets.py`, token/AppRole/Kubernetes auth, fail-closed option); dev Vault overlay `ops/compose/docker-compose.vault.yml`; verified against a real Vault 2.1.2; rotation runbook updated. No production deployment reads from Vault yet |
| ENG-100 | Phase 5 | Security | Rate limiting, WAF, CAPTCHA | Partially Implemented | nginx per-IP limits/body caps/headers + API token bucket, honeypot, optional Turnstile; optional ModSecurity + OWASP CRS front (`ops/compose/docker-compose.waf.yml`; SQLi/XSS probes blocked, normal traffic passes). Since 2026-10-09 the player renders Turnstile explicitly (one token per submission, reset after each send) and the API can require it: `REQUIRE_CAPTCHA=1` refuses web and voice-note submissions without a verified token, and fails closed when `TURNSTILE_SECRET` is missing (tests in `test_api.py`). Gaps: no load test of the limits; CAPTCHA is not on by default, and `docker-compose.yml` does not yet pass `TURNSTILE_*` / `REQUIRE_CAPTCHA` to the api service |
| ENG-101 | Phase 5 | Operations | Backups | Completed | `scripts/backup.sh`/`restore.sh`: dumps + `pg_basebackup` with WAL archiving (compose + k8s), 14-day retention, `restore.sh --target-time`. PITR drill on real Postgres in compose: a bad write after T was rolled back to T (new timeline 2). k8s side not drilled |
| ENG-102 | Phase 5 | Product | Multi-persona/multi-station, personalisation, sponsorship | Partially Implemented | Multi-persona/multi-voice programs on a schedule (`content/programs.yaml`), sponsor reads with caps. Since 2026-10-09 paid reads (sponsors.yaml `kind` other than `house`) are labelled: spoken `sponsor_label` (station.yaml, default "Sponsored by {name}.") unless the copy already says so, in promo slots and show sponsor blocks; the item is titled "Sponsored: <name>" and marked `sponsored` (tests in `test_station_programs.py`). Gaps: no multi-station, no personalisation |
| ENG-103 | Phase 5 | AI / Selector | Embedding similarity (pgvector) | Completed | `selector/similarity.py` metadata vectors written at ingest to `track_embeddings`; on Postgres a pgvector `vector(36)` column + HNSW index queried with `<=>`, Python cosine fallback on SQLite; `RuleSelector` uses it as a scoring input (`StoreSimilarity`). Verified on `pgvector/pgvector:pg16` and plain Postgres 16 |
| ENG-104 | Phase 5 | AI / Infrastructure | Self-hosted TTS/ASR/LLM option | Partially Implemented | Piper TTS adapter (licence-gated), Ollama LLM adapter (run for real with llama3 / llama3.2:1b), faster-whisper ASR adapter (not run). Commercial licences not verified |
| ENG-105 | Phase 5 | Cost | Cost levers and usage dashboards | Completed | Rendered-voice cache (`tts/cache.py`, hits recorded as `tts_cache_hit`/`tts_chars_saved`) and voice tiers per kind/program (`content/voices.yaml`); `usage_events` per segment. Since 2026-10-09: LLM tokens from the Claude (`usage`, incl. cache tokens) and Ollama (`prompt_eval_count`/`eval_count`) replies, counted for every attempt including guardrail-rejected ones, recorded as `llm_tokens_input`/`llm_tokens_output` per model; stream bandwidth per Icecast mount recorded as `bandwidth_mb` by the API poller (estimated as listeners × bitrate × time, since Icecast's public status has no byte counters; HLS/CDN traffic not included). Analytics tab shows TTS characters, LLM tokens and bandwidth KPIs plus the per-kind table. Tests in `test_content_llm.py`, `test_station_programs.py`, `test_api.py` |
| ENG-106 | Phase 5 | Milestone | Phase 5 exit: 5k listener load test | Partially Implemented | `tools/load_test.py` harness (tested locally); not run at scale |
| ENG-110 | Legal | Licensing | Music licensing | Partially Implemented | Checklist draft `docs/decisions/music-licensing-checklist.md` (items to verify with counsel); demo library is synthetic |
| ENG-111 | Legal | Compliance | AI disclosure | Completed | `disclosure` clock slot / `DISCLOSURE_EVERY_MIN`, `station.yaml` disclosure line + page shown on the player, persona never claims to be human. Wording for the client pending review (`docs/decisions/ai-disclosure.md`) |
| ENG-112 | Legal | Compliance | Voice rights and consent records | Partially Implemented | Custom voices refused without a valid consent record (registry + TTS router); `content/consent.yaml` + `consent_records` table. No signed consent documents |
| ENG-113 | Legal | Privacy | Privacy and data retention | Completed | AC met: consent captured per submission; daily automated purge (`PURGE_LISTENER_DATA_DAYS`, default 30) deletes listener requests, voice-note audio, expired listener consent records and their consent audio (`CONSENT_AUDIO_DIR`). Open items: no formal GDPR/DPDP review; policy is a draft |
| ENG-114 | Legal | Safety | Safety policy enforcement | Completed | Advice/emergency/"I'm human" rules on both sides, escalation path, red-team validated; policy text draft in `docs/decisions/safety-policy.md` |
| ENG-120 | Integration | Playout chain | Orchestrator -> Liquidsoap -> Icecast | Completed | Orchestrator → Liquidsoap → Icecast verified live on 2026-10-08: pushed items air in order on `/live.mp3`, the safe playlist covers an empty queue (`docs/reports/live_stack_verification_2026-10-08.md`) |
| ENG-121 | Integration | Content pipeline | Content pipeline integration | Completed | Context → LLM (persona) → guardrails/moderation → TTS router (program voice, SSML/lexicon) → FX → bed/duck → QA → `segments` row → push |
| ENG-122 | Integration | Data sources | Data sources into the Context Builder | Completed | Weather (structured), requests, news (RSS), trivia |
| ENG-123 | Integration | Reliability | Failure-handling matrix integration | Partially Implemented | Fallbacks verified live: generic fallback clips, music instead of unapproved content, emergency rotation on silence, standby failover, and recovery after killing each service (orchestrator 8 s, Liquidsoap 8–12 s, API 4 s, Redis 1 s, Postgres 3 s, Icecast 4–5 s). CDN/HLS-cache row not testable (no CDN) |
| ENG-124 | Integration | Frontend / API | API <-> frontends | Partially Implemented | Player and console use relative `/api` paths; every admin and player screen exercised in headless Chrome against the API (`vite preview` + uvicorn + Liquidsoap stand-in), and the admin actions against the live stack via the API. Not yet clicked through on the nginx-served stack; no mobile app |
| ENG-130 | Testing | Unit tests | Unit tests | Completed | 400 passed, 9 skipped (2026-10-09) (Postgres tests need `AIRJ_TEST_PG_URL`; real-LLM regression needs `RUN_LLM_REGRESSION`), incl. 24 h selector simulation, SSML/XML validity, lifecycle, API, storage, worker, vault, distribution |
| ENG-131 | Testing | AI / LLM | Prompt regression suite (200 contexts) | Partially Implemented | `tests/test_prompt_regression.py`: 200 contexts through the offline writers pass all checks; tone/persona scoring (`tools/tone_score.py`) with thresholds and a history file (`RJ_TONE_HISTORY`). Real-LLM mode: Ollama llama3 passed 4 of 20 contexts; Claude mode not run |
| ENG-132 | Testing | Audio QA | Audio QA | Completed | `audio/qa.py` gates every rendered segment (`AUDIO_QA_GATE`, default on): a failing render is redone once, then replaced by music/fallback and logged as `failed`. Checks loudness, true peak, clipping, silence, length per kind, song-intro/outro ducking and bed ducking measured on the output |
| ENG-133 | Testing | Integration | 1 hour of air-ready content | Completed | `tools/soak.py --render --hours 1`: real pipeline (template writer, edge-tts, mixing, guardrails, QA) against the telnet stand-in. 2026-10-08 run: 1 hour of air, 0 underruns, minimum buffer 573.7 s, 0 QA failures of 135 checked (`docs/reports/render_soak_1h_template_edge_2026-10-08.md`) |
| ENG-134 | Testing | Chaos | Chaos tests | Completed | Injected failures in tests and soak, plus live kill drills of every service on 2026-10-08 with recovery times recorded and a continuous listener capture (ENG-123) |
| ENG-135 | Testing | Soak | 72-hour soak test | Partially Implemented | `tools/soak.py` (simulate + live `--stream` monitor) ready; not run |
| ENG-136 | Testing | Load | 1k–5k listener load test | Partially Implemented | `tools/load_test.py` ready; not run at scale |
| ENG-137 | Testing | Human evaluation | Weekly human listening panel | Partially Implemented | `tools/listening_panel.py` + CSV template; no panel yet |
| ENG-138 | Testing | Security / Safety | Red-team adversarial suite | Completed | `tests/test_redteam.py` + `tests/data/redteam.yaml` (93 cases: injection, PII bait, jailbreaks, politics, advice, ta/hi profanity, unicode tricks) |
| ENG-140 | Deployment | Docker Compose | Docker Compose MVP (single VM) | Completed | Compose project `ai-rj`: icecast, liquidsoap, orchestrator, postgres, redis, api, web, prometheus, grafana + profiles `ops`, `logs`, `cdn`, `storage`, `ha`, `worker`, `restore`. 2026-10-09 on the dev machine: `./airj start` brings up all nine services healthy (stream on 8000, API on 8080, web on 80), and a second `./airj start` recreates nothing. The repeated recreation was caused by Docker's default provenance attestation (a timestamp in every build with the containerd image store); `airj`/`airj.ps1` now set `BUILDX_NO_DEFAULT_ATTESTATIONS=1`, and a `.dockerignore` keeps bytecode, renders, npm output and `.env` out of the api/web build context. Note: Compose fills `ANTHROPIC_API_KEY`/`GOOGLE_API_KEY` from the calling shell, so starting from a shell with different values still recreates api/orchestrator (by design). Not yet run on a VM (ENG-141) |
| ENG-141 | Deployment | Infrastructure | VM provisioning | Partially Implemented | `scripts/provision_vm.sh` + `ops/cloud-init.yaml`; not run on a VM |
| ENG-142 | Deployment | Kubernetes | Kubernetes deployment | Partially Implemented | 17 manifests (adds postgres, redis, api, web, backups, standby) pass `kubernetes-validate --strict` (1.31); not applied to a cluster |
| ENG-143 | Deployment | Documentation | Operational documentation | Completed | Runbooks `docs/runbooks/` (on-call, dead air, safe mode, failover, restore, secret rotation incl. Vault, release/rollback), persona bible, decision records, `docs/distribution.md`, START_HERE/DEPLOYMENT/k8s README; developer SETUP, new DEVELOPER_GUIDE and user guide refreshed 2026-10-08. 2026-10-09: DEVELOPER_GUIDE (repeatable builds, Prometheus/Grafana in the core stack, `AIRJ_WEB_PORT` with Grafana on :3000, cdn/storage profiles, `dev_sink.py`, new settings, storage publish and token metering in the pipeline, persona versions and sponsors in common changes, `.env.example` must hold no real keys) and USER_GUIDE (Grafana link, anti-spam check, iOS volume, sponsored reads, Persona versions & A/B section, usage KPIs, `storage` status field, new troubleshooting rows) |
| ENG-150 | Final Validation | Metrics | Success metrics validation | Partially Implemented | Template `docs/decisions/metrics-validation-template.md`; no measured week |
| ENG-151 | Final Validation | Sign-off | Phase exit sign-off and risk review | Partially Implemented | Checklists + risk table drafted; no sign-off |
