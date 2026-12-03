# Live full-stack verification: 2026-10-08

Clean full-stack run (ENG-140) on Windows 11 + Docker Desktop (Compose v5.2.0), from the repo root:
`./airj start` (compose project `ai-rj`, `docker compose up -d --build`). Writer `template` (see
"Environment notes"), TTS `edge`, Liquidsoap `savonet/liquidsoap:v2.2.4` (`Liquidsoap 2.2.4-1`),
Postgres `pgvector/pgvector:pg16`, Redis 7. All times are UTC. Admin calls use the compose default
`ADMIN_TOKEN` (`Authorization: Bearer dev-admin-token-change-me`) through the web edge on :80.

Several bugs turned up during the run. They were fixed in place, covered by tests, redeployed and
re-verified (see "Bugs found and fixed"). The stack was left stopped (`./airj stop`).

## Summary

| ENG | Result | Key evidence |
|---|---|---|
| ENG-140 | PASS (notes) | 7 core services up (api/icecast/web healthy, postgres healthy); 8000 public, 8080 loopback, 80 web |
| ENG-003 | PASS for Postgres (after fix); Redis partial | orchestrator on `postgresql+psycopg`; Alembic `0002` applied on start; play_log/segments rows written; Redis used by the API only (orchestrator uses it only with `RENDER_MODE=queue`) |
| ENG-038 / ENG-120 | PASS | `ON AIR` log line per item; pushed AI items air in order at track boundaries; safe playlist covers an empty queue |
| ENG-039 | PASS | 120 s of `/live.mp3`: I = -19.4 LUFS, no silence >= 2 s; Icecast status shows mounts, titles, listener counts |
| ENG-090 | PARTIAL | `/live.aac` plays: AAC-LC 44.1 kHz stereo, about 64 kbps. HE-AAC needs an fdk-aac image; not tested on a phone |
| ENG-091 | PASS (local) | `/hls/live.m3u8` via the web edge: 6 x 4 s segments, ffprobe aac, 15 s decode at -18.8 LUFS; HLS kept advancing through an Icecast crash. hls.js/native/CDN not tested |
| ENG-093 | PASS | Liquidsoap `POST /internal/now-playing` returns 200; `/api/now-playing` follows the air; SSE delivered 8 changes in 120 s incl. `link`/`trivia`/`weather_time`; `X-Accel-Buffering: no` |
| ENG-058 / ENG-059 | PASS after fix | Skip, Safe mode, Mute RJ, Emergency on/off against the real Liquidsoap; 401 without token; audit rows |
| ENG-084 | PASS | harbor tone on air 19 s after connect, back to the queue 19 s after disconnect |
| ENG-085 | PASS | dump cut the delayed live audio at once; live stayed off until `/rearm` |
| ENG-066 | PASS after fix | injected silence: 5.1 s on air, then the emergency rotation, handed back when sound returned; `EmergencyJingleOnAir` fired in Alertmanager (after the fix) |
| ENG-097 | PASS | primary killed: the listener moved to `standby.mp3` within the 2 s poll (AC < 30 s), with no audio gap in its 100 s capture |
| ENG-123 / ENG-134 | PASS (after fixes) | crash drills on orchestrator, liquidsoap, api, redis, postgres, icecast with recovery times below |
| ENG-063 / ENG-064 | PASS (staged) | Prometheus scraped 7/7 targets; 3 groups / 20 rules loaded; `OrchestratorStale` and `EmergencyJingleOnAir` fired in Alertmanager |

## ENG-140: clean full-stack run

```
./airj start            # first attempt: pip download failed with "Name or service not known" (host DNS outage
                        # at 11:46 IST, also seen by the render soak); retry: SUCCESS in 1:47
docker compose ps
api            ai-rj-api                   Up (healthy)   127.0.0.1:8080->8080/tcp
icecast        ai-rj-icecast               Up (healthy)   0.0.0.0:8000->8000/tcp
liquidsoap     savonet/liquidsoap:v2.2.4   Up             127.0.0.1:8005->8005/tcp
orchestrator   ai-rj-orchestrator          Up
postgres       pgvector/pgvector:pg16      Up (healthy)   5432/tcp
redis          redis:7-alpine              Up             6379/tcp
web            ai-rj-web                   Up (healthy)   0.0.0.0:80->80/tcp
```
Web edge: `/`, `/admin.html`, `/api/station`, `/listen.m3u`, `/api/health`, `/status-json.xsl` all 200.
`/api/station` returns the new `content/station.yaml` directory metadata (description, genre `Various`,
language `English`, country `IN`, tags).

Notes:
- The AC says "nine services". Core compose has 7 long-running services plus the one-shot `volume-init`; the ops/ha/worker/storage profiles add the rest.
- Every `./airj start` (and `docker compose up -d --build`) **recreates** icecast/api/orchestrator/web even when nothing changed. The compose config hash is identical; most likely BuildKit provenance attestations give each build a new image digest on Docker Desktop's containerd store. Result: a no-op `airj start` on a running station drops every listener. Not changed. Suggested fix: build first and `up -d` without `--build`, or set `BUILDX_NO_DEFAULT_ATTESTATIONS=1` in `airj`.

## ENG-003: orchestrator on PostgreSQL

The existing `ai-rj_pgdata` volume had been built by an earlier release with `Store.create_all` (no
`alembic_version`, `tracks.genre` TEXT). The orchestrator logged
`tracks.genre is text, not TEXT[]: run alembic upgrade head`, and `alembic upgrade head` itself failed:
`DuplicateTable: relation "schedule" already exists` (revision 0001 re-creates existing tables). **Fixed**
(see bug 1). On the next start, with no manual step:
```
api-1  WARNING store: database has tables but no alembic_version (built with create_all): stamping 0001 before upgrading
api-1  INFO    alembic.runtime.migration: Running stamp_revision  -> 0001
psql: select version_num from alembic_version  -> 0002 ;  tracks.genre data_type -> ARRAY
```
"`alembic upgrade head` on an empty database" was verified on a throwaway `pgvector/pgvector:pg16`
(`AIRJ_TEST_PG_URL=... pytest tests/test_models_postgres.py`: 5 passed). This includes the new legacy-DB tests.

Rows written during the run (play_log since 06:19): plain 47, link 18, weather_time 9, ad 7,
station_id 6, jingle 5, back_announce 4, trivia 3. Segments: aired 51, expired 100, queued 1 at the end.

Redis: `redis-cli client list` shows only the API's connections (now-playing pub/sub). The orchestrator
connects to Redis only with `RENDER_MODE=queue` (`--profile worker`), which was **not exercised live**.

## ENG-038 / ENG-120: orchestrator to Liquidsoap to Icecast

- `docker compose logs liquidsoap`: `ON AIR: <rj_kind> | <artist> - <title>` for every item, e.g.
  `ON AIR: trivia | RJ Nila - Trivia`, `ON AIR: link | Velvet Circuits - Glass Horizons`.
- The orchestrator's `queued rid=... link "Good morning! Up next, Sunday Tangerine by Aria Lumen."` appears
  on air in the same order (now-playing/SSE sequence below).
- Safe playlist covers an empty queue: orchestrator stopped, then `radio.flush_and_skip` at 06:57:17
  gives `ON AIR: safe | AI-RJ House Band - Coral Morning` the same second. The restarted orchestrator's first
  item aired at the next track boundary (06:58:24, `Switch to queue_gate`).

## ENG-039 / ENG-093: listener stream, metadata, now-playing

```
ffmpeg -t 120 -i http://localhost:8000/live.mp3 -c copy out.mp3          # 120.0 s, 128 kbps
ffmpeg -i out.mp3 -af "ebur128,silencedetect=n=-50dB:d=2" -f null -     # I: -19.4 LUFS, LRA 3.4 LU, no silence
```
Icecast status (sampled every 5 s): `live.mp3 L=1 RJ Nila - Trivia`, `... RJ Nila - Weather Time`,
`... Velvet Circuits - Glass Horizons`, `live.mp3 L=2 ...`: titles change, listener counts shown.
SSE (`curl -N http://localhost/api/now-playing/stream`, 120 s):
```
06:28:32 plain Glass Horizons | 06:28:58 trivia Trivia | 06:29:13 plain Paper Lanterns
06:29:39 jingle Station jingle | 06:29:42 weather_time Weather Time | 06:30:09 plain Midnight Metro
06:30:28 link Sunday Tangerine | 06:30:51 plain Glass Horizons
```
Headers through the edge: `/live.mp3` and `/api/now-playing/stream` both carry `X-Accel-Buffering: no`.
Not verified: WebSocket `/ws/nowplaying`, and the player UI in a real browser or phone.

## ENG-090 / ENG-091: AAC and HLS

```
ffprobe http://localhost:8000/live.aac  -> codec_name=aac sample_rate=44100 channels=2 bit_rate=69139
ffmpeg -t 20 -i .../live.aac -af ebur128 -> I: -18.5 LUFS
curl http://localhost/hls/live.m3u8      -> master: CODECS="mp4a.40.2", aac.m3u8 (Cache-Control no-cache, CORS *)
curl http://localhost/hls/aac.m3u8       -> TARGETDURATION 4, 6 segments; segment GET 200 video/mp2t 85 kB
ffprobe http://localhost/hls/live.m3u8  -> aac 44100 stereo (+ timed_id3); 15 s decode I: -18.8 LUFS
```
- ENG-090 asks for **HE-AAC**. The mount is AAC-LC (the official image has no fdk-aac), as documented in station.liq.
- HLS during an Icecast crash (07:03:17): `MEDIA-SEQUENCE` kept advancing 115 → 121 at 4 s steps while Icecast returned `000`.
- Not tested: hls.js in a browser, native iOS player, and a CDN in front.
- Observation: after a Liquidsoap restart the HLS media sequence restarts at 1 without `EXT-X-DISCONTINUITY`. Some players may stall until reload. Not changed.

## ENG-058 / ENG-059: admin controls on the real Liquidsoap

| Control | Command | Result |
|---|---|---|
| auth | `POST /api/admin/skip` without token | `401` |
| status | `GET /api/admin/playout` | `{"reachable":true,"role":"primary","safe_mode":false,"emergency":false,"live_dumped":false,"delay_s":7.0,"harbor":true,...}` |
| Skip | `POST /api/admin/skip` at 06:40:10.598 | orchestrator `admin command: skip` at 06:40:10.624; `ON AIR: back_announce` the same second |
| Safe mode on | `POST /api/admin/safe-mode {"on":true}` at 06:47:44 | 06:47:47 `safe mode: removed 17 of 17 queued RJ item(s) from Liquidsoap (304s)`; queue becomes plain 25 + jingle 2, refilled to 616 s with music |
| Safe mode off | `{"on":false}` | RJ items are generated again for new slots |
| Mute RJ on | `POST /api/admin/mute-rj {"on":true}` at 06:54:02 | 06:54:06 `RJ muted: removed 6 of 6 queued RJ item(s) (112s)`; produced promos kept |
| Emergency on/off | `POST /api/admin/emergency {"on":true}` then `{"on":false}` | `ON AIR: emergency` at 06:48:10 (immediate); `ON AIR: plain` at 06:48:16 after off |
| audit | `select actor, action from audit_log` | `admin mute_rj.on`, `admin mute_rj.off`, segment status changes |

Before the fix, Safe mode and Mute RJ only changed slots built after the flag was set. With 600 s queued,
RJ talk kept airing for up to 10 min (bug 4).

## ENG-084 / ENG-085: harbor live input, dump

```
ffmpeg -re -f lavfi -i sine=frequency=440 -ac 2 -c:a libmp3lame -b:a 128k -content_type audio/mpeg \
       -f mp3 icecast://source:hackme-live@localhost:8005/live
```
- Takeover: connect at 06:48:48, then `[live_gate] Switch to live_delay` and `ON AIR: live` at 06:49:07. The 19 s is the 12 s harbor buffer plus the 7 s broadcast delay. Disconnect at 06:49:23; the queue was back on air at 06:49:42 (`ON AIR: plain`).
- Dump: live on air at 06:50:39. `POST /api/admin/dump` at 06:50:44 returned `{"dumped":true,"liquidsoap":"dumped"}` and `[air] Switch to guard_gate` at 06:50:44: programming back immediately. Status showed `live_dumped:true`. `POST /api/admin/rearm` at 06:50:59: live back on air at 06:50:59.
- Observations, not changed:
  - Live items carry an empty title (now-playing shows `live` with no title).
  - The queue track paused under live resumes where it stopped. The orchestrator's buffer estimate is therefore low by the live duration, which is harmless (it only fills sooner).

## ENG-066: silence detection and emergency rotation

A 30 s silent FLAC was pushed through Liquidsoap's priority queue
(`urgent.push annotate:...:/data/tmp/silence_drill_30s.flac`), with a listener capture running:
```
06:52:53 ON AIR: drill | drill - Silence drill
06:52:58 [air] Switch to ... ; ON AIR: emergency | AI-RJ House Band - Copper Harvest
06:53:23 [guard_gate] Switch to blank_guard ; ON AIR: plain | Velvet Circuits - Midnight Metro
capture: silence_start 27.81 / silence_end 32.92 (5.1 s = BLANK_MAX_S), I: -20.2 LUFS
```
- Alert: `EmergencyJingleOnAir` did **not** fire at first. Bug 6: the counter series appeared already at 2, so `increase()` returned 0. After the fix it fired 20 s after an emergency: Alertmanager `EmergencyJingleOnAir critical active 2026-10-08T07:12:50Z`.
- `SilenceOnStream` still references `silence_seconds_on_stream`, which nothing exports. The listener probe (`ListenerProbeFailed`) and `EmergencyJingleOnAir` cover the case. Not changed.
- Loudness: integrated loudness measured -19.4 (120 s normal), -19.7 (247 s chaos window) and -20.2 (silence drill incl. emergency rotation). It sits at the bottom of the AC's -20..-12 range and slightly outside it in the drill window, although station.liq normalizes to -16. **Risk, not changed**: worth raising the normalize target or checking the safe/emergency assets' levels.

## ENG-097: active/standby

```
docker compose --profile ha up -d liquidsoap-standby      # standby.mp3 / standby.aac mounts appear
listener: ffmpeg -t 100 -i http://localhost:8000/live.mp3 -c copy ha_capture.mp3
06:54:46 live.mp3=1 standby.mp3=0
06:55:01 docker compose kill liquidsoap      -> 06:55:01 standby.mp3=1 (listener moved by Icecast fallback)
06:55:37 docker compose start liquidsoap     -> 06:55:44 live.mp3=1 standby.mp3=0 (fallback-override)
capture: 100.0 s, silencedetect (-50 dB, 0.5 s): none
```
Failover took less than the 2 s polling interval (AC < 30 s), with no audible gap for the listener.

## ENG-123 / ENG-134: kill and restart drills

`docker kill` counts as a manual stop for `restart: unless-stopped` (the container stays down). Crashes
were therefore simulated by making PID 1 exit inside the container, so the restart policy applies.
A listener capture (`/live.mp3`) ran across the orchestrator, api, redis and postgres drills: 247 s
continuous, I = -19.7 LUFS, and no silence longer than 1.3 s. The 1.1–1.3 s pauses are inside spoken
items, below QA's 2 s dead-air limit. The capture ended when Icecast was killed.

| Failure | How | Recovery |
|---|---|---|
| Orchestrator crash | `kill -TERM 1` (06:58:52) | auto-restarted, working again in 8 s. After the fix it **adopts** Liquidsoap's queue (`adopted 33 item(s) ... (663s)`) instead of queuing another 600 s on top |
| Orchestrator down + queue empty | `docker kill` + `radio.flush_and_skip` (06:57:17) | safe playlist on air in the same second. After `docker compose start` (06:57:42): first push at 06:57:56; it aired at the next track boundary (06:58:24) |
| Liquidsoap restart | `docker compose restart liquidsoap` (06:45:0x) | `/live.mp3` mount back in 8 s, orchestrator refilling in 12 s, one warning `Liquidsoap lost 32 queued item(s) (596s of audio): restarted? refilling`. Listeners on `/live.mp3` are disconnected unless the standby runs (ENG-097) |
| Liquidsoap killed (HA) | `docker compose kill liquidsoap` | listeners on standby within 2 s, back on primary 7 s after it restarted |
| API crash | `kill -TERM 1` (07:02:17) | `/api/health` 200 again in 4 s; audio unaffected |
| Redis crash | `redis-cli shutdown nosave` (07:01:58) | back (PONG) in 1 s |
| Postgres crash | `pg_ctl stop -m immediate` (07:02:24) | `pg_isready` in 3 s; play_log rows kept being written (07:02:46); no store errors in orchestrator logs |
| Icecast crash | `kill -TERM 1` (07:02:52, 07:03:17) | status page back in 4–5 s; Liquidsoap reconnected; HLS uninterrupted |
| LLM error | live, incidentally: Anthropic `400 credit balance is too low` | template writer fallback, items kept airing |
| TTS engine down | render soak, incidentally: edge DNS failure | router fell through to the next engine |

Not driven live: moderation-flag regeneration (covered by unit/red-team tests). "Icecast down → CDN
serves cached HLS" was only partly covered: there is no CDN, but HLS continued from the edge.

## ENG-063 / ENG-064: monitoring and alerts (`--profile ops`)

Host ports 9090/9093 are held by non-Docker processes, so a throwaway override
(`ports: !override` to 19090/19093/13000) was used for this run only:
```
docker compose -f docker-compose.yml -f <scratch>/ops-ports.override.yml --profile ops up -d prometheus alertmanager pushgateway blackbox
targets: alertmanager, api, blackbox_http(icecast status, web /healthz), blackbox_liquidsoap(tcp 1234), prometheus, pushgateway: all "up"
rules: 3 groups, 20 rules ; airj_buffered_seconds{job="api"} 597.6
docker compose stop orchestrator (07:05:46) -> OrchestratorStale pending 07:08:11, firing 07:09:14
Alertmanager: OrchestratorStale critical active "Orchestrator loop stuck (status.json 188.8 s old)"
emergency on/off (07:12:30) -> EmergencyJingleOnAir firing 07:13:08 (after bug 6 fix)
```
`LowBuffer*` cannot fire while the orchestrator is down: the buffer value comes from the stale status.json.
`OrchestratorStale` is the alert for that case. Grafana, Loki, the probe and the backup service were not started.

## Bugs found and fixed during the live run

1. **Alembic could not upgrade a database built by `create_all`.** It failed with `DuplicateTable`, and the store never ran migrations itself.
   - `orchestrator/models/store.py`: `Store._migrate_postgres()` runs `alembic upgrade head` on start under a Postgres advisory lock. An unstamped DB is stamped `0001` (genre TEXT) or `head` (current types) first. `DB_AUTO_MIGRATE=0` disables it.
   - `0002_pg_types_embeddings_sessions.py` is now idempotent: it skips columns already JSONB/ARRAY and tables/indexes that exist, and replaces a b-tree genre index with GIN.
   - Tests: `tests/test_models_postgres.py` (3 new, run on a throwaway pgvector:pg16).
2. **A restarted orchestrator ignored what Liquidsoap still had queued.** It queued another 600 s behind about 1000 s left over (48 requests seen), so time/weather lines would air about 10 min late. Leftover items never reached play_log, and the janitor could delete their files.
   - `Playout.adopt()` reads `request.metadata` for each queued/on-air rid of the `radio` queue and restores the item from the schedule log (`Store.last_scheduled`), falling back to the metadata and file length.
   - An adopted item that started while no orchestrator ran is play-logged (`Store.open_play`).
   - Segments still `queued` but no longer in Liquidsoap are expired at start (`expired 64 queued segment(s) left over from an earlier run`).
3. **A Liquidsoap restart was reported as N "item never aired (undecodable?)" errors**, which inflated `airj_vanished_total`, and those segments stayed `queued` forever. Now: one warning, `Playout.lost_total` / `airj_queue_lost_total`, and an `on_lost` hook that expires the segments.
4. **Safe mode / Mute RJ did not touch the RJ items already queued** (up to TARGET_BUFFER_S of RJ talk after "stop").
   - station.liq has a new `airj.remove <rid>...` command (`radio.set_queue`, Liquidsoap 2.2.4). The orchestrator removes queued RJ items when either flag switches on; music stays in order and the buffer refills with music.
   - Held approval slots get the same filter under Safe mode.
5. **HLS "Rename failed! ... different file system"** every segment (non-atomic playlist writes): `output.file.hls(temp_dir=hls_dir, ...)`.
6. **`EmergencyJingleOnAir` could not fire for the first emergency after an API start.** The series only appeared on the first post and `increase()` ignores a new series' first value. `api/api_state.py` now exports `emergency`/`safe`/`live` at 0 from start. The stale "NOT YET EXPORTED" comment in `ops/prometheus/alerts.yml` was corrected.
7. Edge headers: the stream location got a duplicate `Cache-Control` from my first nginx change (Icecast already sends one); removed.

All station.liq changes type-check on 2.2.4 (`ops/check_configs.sh`), and `k8s/01-configmap.yaml` was re-synced.

## Environment notes (not code bugs)

- `./airj start` loads `configs/local.env` and exports its empty `ANTHROPIC_API_KEY`, so the station runs the template writer. Plain `docker compose up` in `<POC>` reads `<POC>/.env` instead, which has a key and `RJ_LLM_MODEL=claude-3-5-sonnet-20241022`. That key returns `400 credit balance is too low`, so every item costs 3 failed calls before the template fallback. The two entry points behave differently.
- `<POC>/.env.example` (committed in 81c8f2f) contained real-looking Anthropic and Google API keys. They were blanked in the working tree, but they are still in git history and should be rotated.
- Postgres warns `database "airj" has a collation version mismatch` (2.41 vs 2.36): the existing volume was created by a different image. Fix with `REINDEX DATABASE airj; ALTER DATABASE airj REFRESH COLLATION VERSION;`. Not done.

## Not verified, and why

- Redis from the orchestrator (`RENDER_MODE=queue` with `--profile worker`): out of the requested scope and not started.
- HE-AAC (ENG-090): needs a custom fdk-aac image. Mobile playback and the browser/hls.js/iOS checks need devices or a browser.
- WebSocket `/ws/nowplaying`: SSE and REST were verified instead.
- CDN in front of HLS; Grafana, Loki, probe and backup in the ops profile.
- Object-storage publishing from station.py (`get_storage().publish`) is still pending the user's decision; it was not touched.

## Cleanup

- Removed: `liquidsoap-standby`, `prometheus`, `alertmanager`, `pushgateway` and `blackbox` containers; the `ai-rj_promdata` volume (created fresh by this run); the throwaway `airj-pg-test` container; `/data/tmp/silence_drill_30s.flac`.
- Kept: `ai-rj_hls`, `ai-rj_pgdata` and `ai-rj_redisdata` (pre-existing; pgdata was migrated to 0002 in place). Also `ai-rj_walarchive`: created by this run's first `./airj start`, but it is the core stack's WAL archive, not a throwaway.
- `./airj stop` at the end: no `ai-rj` containers remain.
