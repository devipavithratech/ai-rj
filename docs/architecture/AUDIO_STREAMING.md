# Audio Streaming (Broadcasting) in AI-RJ

**Question:** Is there any code for broadcasting, that is, audio streaming, in this project?

**Answer: yes.** The station broadcasts a continuous 24×7 stream in three formats:

| Format | Address | Settings |
|---|---|---|
| MP3 | `http://<host>:8000/live.mp3` | 128 kbps |
| AAC | `/live.aac` | AAC-LC, 64 kbps |
| HLS | `/hls/live.m3u8` | AAC, 96 kbps, 4-second segments |

The streaming chain is built, runs in Docker Compose, and was verified live on 2026-10-08 and 2026-10-09 (`<POC>/docs/reports/live_stack_verification_2026-10-08.md`). The players connect over HTTP. There is no FM or DAB transmitter code; the plan for an FM client feed is in `docs/tasks/client_fm_integration_task.md`.

**Path shorthand:** `<POC>` = `ai-rj-poc-implementation-assets/architecture/station-orchestrator-poc/ai_rj_station`

---

## 1. Signal flow

```text
 Orchestrator (Python)                    renders talk + picks songs, keeps a 10-min buffer
   │  telnet liquidsoap:1234  "radio.push annotate:title=..,artist=..,rj_kind=..:<file>"
   ▼
 Liquidsoap 2.2.4  (liquidsoap/station.liq)
   sources:     live harbor (:8005, 7 s delay + dump)  >  urgent queue  >  radio queue  >  safe playlist
   guards:      blank detection → emergency jingles/safe music
   processing:  loudness AGC (-15 LUFS) → compressor → limiter → -1.5 dBFS ceiling
   │
   ├──► Icecast :8000  /live.mp3  (MP3 128k)      ─┐
   ├──► Icecast :8000  /live.aac  (AAC-LC 64k)     ├─► nginx web edge (:80) ─► (optional CDN :8088) ─► listeners
   ├──► HLS files  /hls/live.m3u8 + .ts (AAC 96k) ─┘
   └──► POST http://api:8080/internal/now-playing  ─► API ─► SSE / WebSocket (+ Redis) ─► player "now playing"

 Standby Liquidsoap (--profile ha) ─► Icecast /standby.mp3, /standby.aac
   Icecast moves listeners to the standby mount automatically when the primary drops.
```

## 2. Where the code is

### 2.1 Playout engine: Liquidsoap (`<POC>/liquidsoap/station.liq`)
This is the broadcast core. It is pinned to `savonet/liquidsoap:v2.2.4`.

- **Sources** (listed from highest priority):

  | Source | Defined with | Purpose |
  |---|---|---|
  | Live input | `input.harbor(id="live")` on port 8005 | A presenter or caller, played through a 7-second delay that the dump button can cut |
  | Urgent queue | `request.queue(id="urgent")` | Announcements that must play next |
  | Radio queue | `request.queue(id="radio")` | The normal programme; switched off in safe mode |
  | Safe playlist | `data/safe/` | Music that always plays when nothing else is available |

  An optional client feed (`input.http` or a harbor mount) can take the place of the safe music.
- **Dead-air protection:** `blank.strip` detects more than `BLANK_MAX_S` seconds of silence. When that happens, an emergency rotation of jingles and safe music takes over, and it hands back as soon as sound returns.
- **Loudness:** a `normalize` AGC targets `LOUDNESS_TARGET_LUFS` (default -15). A glue compressor, a limiter and a -1.5 dBFS hard ceiling follow it.
- **Outputs:**
  - `output.icecast` MP3 128 kbps on `MP3_MOUNT` (default `live.mp3`).
  - `output.icecast` AAC-LC 64 kbps on `AAC_MOUNT` (`live.aac`, switched by `AAC_ENABLED`).
  - `output.file.hls` (4 s segments, 6 in the playlist) into `HLS_DIR`. `persist_at="hls_state.json"` keeps the media sequence across restarts.
- **Operator commands over telnet:**

  | Command | What it does |
  |---|---|
  | `airj.skip` | Skips the current item |
  | `airj.safe_mode on\|off` | Stops or resumes the radio queue |
  | `airj.emergency on\|off` | Forces the emergency rotation on or off |
  | `airj.dump` | Cuts the delayed live audio |
  | `airj.rearm` | Brings the live input back after a dump |
  | `airj.remove <rid>` | Removes an item from the queue |
  | `airj.status` | Reports the playout state on one line |

- **Now-playing:** on every new track it sends `{title, artist, rj_kind, rid, role}` to the API in a background thread, so a slow API never stalls the audio.
- **Standby role** (`PLAYOUT_ROLE=standby`): plays only to the `standby.*` mounts, with no harbor input, no HLS output and no now-playing posts.
- **Kubernetes copy:** `k8s/01-configmap.yaml` holds a byte-identical copy, kept in sync by `ops/sync_k8s_configmaps.py`.

### 2.2 Streaming server: Icecast (`<POC>/icecast/`)
- **`Dockerfile`:** Debian 12 with icecast2, listening on port 8000, with a health check on `/status-json.xsl`.
- **`entrypoint.sh`:** fills in `icecast.xml.tmpl` from the environment. Settings:

  | Setting | Purpose |
  |---|---|
  | `ICECAST_SOURCE_PASSWORD`, `ICECAST_RELAY_PASSWORD`, `ICECAST_ADMIN_PASSWORD` | Passwords; each also has a `*_FILE` form for secrets |
  | `ICECAST_MAX_CLIENTS` | Listener limit (default 200) |
  | `ICECAST_HOSTNAME` | Public host name |
  | `ICECAST_YP=1` | Lists the station in an Icecast directory |
  | `ICECAST_STREAM_NAME` and related metadata | Station name, description, genre and URL |

- **`icecast.xml.tmpl`:** defines the `/live.mp3` and `/live.aac` mounts. Each falls back to its `/standby.*` mount (`fallback-override=1`). The template also sets CORS headers and burst-on-connect.

### 2.3 Orchestrator → Liquidsoap client (`<POC>/orchestrator/playout/__init__.py`)
- The `Playout` class opens a telnet connection to `LS_HOST:LS_PORT` (default `liquidsoap:1234`).
- **`push()`** queues a file with its title, artist and `rj_kind` metadata. With `queue="urgent"` it goes to the urgent queue.
- **Other methods:**

  | Method | What it does |
  |---|---|
  | `skip()` | Skips the current item |
  | `remove()` | Removes queued items |
  | `emergency()`, `dump()`, `rearm()` | Send the matching operator commands |
  | `refresh()` | Tracks what is on air and what is queued |
  | `buffered_seconds()` | Reports how much audio is queued ahead |
  | `adopt()` | After an orchestrator restart, takes over the queue Liquidsoap already holds, so nothing is lost |

- `orchestrator/station.py` uses it to keep the 10-minute buffer full (`TARGET_BUFFER_S`). It also handles safe mode and Mute RJ (removing queued talk) and urgent inserts.

### 2.4 Web edge and HLS delivery (`<POC>/web/nginx.conf`, `<POC>/ops/cdn/nginx.conf`)
- **nginx web edge:**
  - Proxies `/live.mp3`, `/live.aac` and `/standby.*` to Icecast with buffering off.
  - Serves `/hls/*.m3u8` (cached for no more than 2 s) and the segments (cached for 60 s) from the shared `hls` volume.
  - Proxies `/api`, `/ws` and `/listen.pls|m3u|xspf` to the API.
- **Optional CDN stand-in** (compose profile `cdn`, port 8088): caches segments for 10 minutes and playlists for 1 second, and keeps serving stale copies if the origin goes down.

### 2.5 API: now-playing and listener data (`<POC>/api/`)
- **Now-playing:**
  - `POST /internal/now-playing` receives the callback from Liquidsoap and is protected by `X-Internal-Token`.
  - `NowPlayingHub` keeps the current item and the history, and fans updates out over SSE (`/api/now-playing/stream`) and WebSocket (`/ws/nowplaying`). Redis carries them across API replicas.
- **Station info and playlists:**
  - `/api/station` returns the stream addresses.
  - `/listen.pls`, `/listen.m3u` and `/listen.xspf` are playlist files for external players (`api_distribution.py`).
- **Listener figures:**
  - An Icecast stats poller records listeners per mount and estimates bandwidth.
  - `POST /api/listen/events` collects listening-session beacons from the player.
- **Admin controls:** skip, emergency, dump, re-arm and playout status (`admin_routes.py`).

### 2.6 Web player (`<POC>/web/src/player/`)
- **`useAudioPlayer.js`:** plays HLS first, natively on Safari or through `hls.js` elsewhere. On an error it falls back to MP3, and it adds a cache-buster so playback joins at the live point. It also drives the lock-screen and Media Session controls.
- **`useNowPlaying.js`:** follows now-playing over SSE and falls back to polling.
- **`useListenBeacons.js`:** sends the listening-session beacons.
- **`public/sw.js`:** never caches stream or HLS files.

### 2.7 Live and phone-in path (`<POC>/realtime/`, scaffolding)
These pieces are built and tested in isolation:

| File | What it does |
|---|---|
| `tts_stream.py` | Streams TTS audio as 20 ms PCM frames (about 193 ms to first audio with edge-tts) |
| `delay.py` | Broadcast delay line with a dump function |
| `session.py` | Turn-taking and barge-in for a call |
| `livekit_agent.py` | WebRTC voice agent (never run) |
| `sip/` | Telephony configuration templates |

**Not built yet:** the Python bridge that would feed this audio into Liquidsoap's harbor input. Today, live audio reaches air only from an external source client (for example BUTT or ffmpeg) connecting to harbor port 8005.

### 2.8 Operations and testing
- **Compose services:**

  | Service | Port / profile |
  |---|---|
  | `icecast` | `8000` |
  | `liquidsoap` | harbor on `127.0.0.1:8005`; telnet 1234 is not published |
  | `web` | `${WEB_PORT:-80}` |
  | `cdn` | profile `cdn`, port 8088 |
  | `liquidsoap-standby` | profile `ha` |
  | `probe` | profile `ops` |

- **Kubernetes:** `k8s/04-icecast.yaml`, `05-liquidsoap.yaml`, `15-liquidsoap-standby.yaml`, the ingress routes for `/live.*`, and NetworkPolicies that keep telnet and harbor internal.
- **Listener probe:**
  - `orchestrator/probe.py` records the public stream and detects silence.
  - `ops/probe/probe_push.py` pushes the results (silence, loudness, bitrate) to Prometheus.
- **Test tools:**

  | Tool | What it checks |
  |---|---|
  | `tools/load_test.py` | Many concurrent listeners on the Icecast mounts (HLS not covered) |
  | `tools/soak.py --stream` | Long-running monitoring of the live stream for silence |
  | `tools/soak.py --simulate` / `--render` | The full station loop against a fake Liquidsoap |

- **Alerts** (`ops/prometheus/alerts.yml`): `SilenceOnStream`, `IcecastDown`, `LiquidsoapUnreachable`, `EmergencyJingleOnAir`, `LoudnessDrift`, `LowBuffer`, `ListenerProbeFailed`.
- **Outside `<POC>`:** `ai-rj-poc-implementation-assets/architecture/single-song-ducking-poc/rj_poc.py` has an early `push_to_liquidsoap()` helper (it uses the metadata key `kind`, not `rj_kind`).

## 3. Settings that control streaming

| Setting | Default | Where |
|---|---|---|
| `ICECAST_HOST` / `ICECAST_PORT` | `127.0.0.1` / `8000` (compose sets the host to `icecast`) | Liquidsoap |
| `ICECAST_SOURCE_PASSWORD[_FILE]` | `hackme` (change it) | Liquidsoap, Icecast |
| `MP3_MOUNT` / `AAC_MOUNT` / `AAC_ENABLED` | `live.mp3` / `live.aac` / `true` | Liquidsoap |
| `HLS_DIR` | `/hls` in compose | Liquidsoap, nginx |
| `LOUDNESS_TARGET_LUFS` | `-15` | Liquidsoap |
| `BLANK_MAX_S` / `BLANK_THRESHOLD_DB` | `5` / `-45` (`.env.example` uses `-50`) | Liquidsoap |
| `HARBOR_ENABLED` / `HARBOR_PORT` / `HARBOR_PASSWORD` / `BROADCAST_DELAY_S` | `true` / `8005` / `hackme-live` / `7` | Liquidsoap |
| `PLAYOUT_ROLE` | `primary` (or `standby`) | Liquidsoap |
| `NOW_PLAYING_URL`, `INTERNAL_TOKEN` | `http://api:8080/internal/now-playing` | Liquidsoap, API |
| `LS_HOST` / `LS_PORT` | `liquidsoap` / `1234` | Orchestrator, API |
| `STREAM_MP3_URL` / `STREAM_AAC_URL` / `STREAM_HLS_URL`, `PUBLIC_URL` | `/live.mp3`, `/live.aac`, `/hls/live.m3u8` | API, player |
| `ICECAST_MAX_CLIENTS`, `ICECAST_YP`, `ICECAST_STREAM_*` | `200`, `0` | Icecast |
| `WEB_PORT`, `CDN_PORT` | `80`, `8088` | Compose |

The full list is in `<POC>/.env.example`.

## 4. How to listen and check it
1. Start the station from the repository root: `./airj start` (Windows PowerShell: `.\airj.ps1 start`).
2. Listen in any of these ways:
   - Player: `http://localhost/`
   - Direct MP3: `http://localhost:8000/live.mp3`, also playable in VLC
   - HLS: `http://localhost/hls/live.m3u8`
3. Check the outputs:
   - Icecast status: `http://localhost:8000/status-json.xsl`
   - Playout state: the admin console **Live** tab, or `airj.status` over telnet from inside the Docker network.
   - Loudness of a capture: `ffmpeg -i http://localhost:8000/live.mp3 -t 60 -af ebur128 -f null -`

## 5. What is verified and what is still open

| Item | State |
|---|---|
| Orchestrator → Liquidsoap → Icecast MP3/AAC/HLS | Verified live (ENG-120, 038, 039) |
| Silence → emergency rotation, loudness -15.9 LUFS through the drill | Verified live (ENG-066) |
| Standby failover (listeners moved within about 2 s) | Verified live (ENG-097) |
| HLS continuity across a Liquidsoap restart (`persist_at`) | Verified live (ENG-091) |
| Harbor live input, 7 s delay, dump/re-arm | Verified live (ENG-084, 085) |
| Now-playing over SSE/WebSocket | Verified live (ENG-093) |
| HE-AAC (needs a private fdk-aac Liquidsoap image) | Open (ENG-090) |
| A real CDN in front of HLS | Open (ENG-091, 123) |
| Load test at 1k–5k listeners | Open (ENG-106, 136) |
| Realtime (WebRTC/SIP) → harbor bridge | Not built (ENG-080, 086) |
| Standby plays safe music only, not the AI queue | By design today |

Small inconsistencies to tidy up:
- `BLANK_THRESHOLD_DB` defaults to -45 in `station.liq` but is -50 in `.env.example`.
- `docs/runbooks/README.md` still describes a "-1 dBFS limiter"; the actual ceiling is -1.5 dBFS.
- `scripts/service-names.txt` lists `orchestrator:8000`, but the orchestrator publishes no port.
