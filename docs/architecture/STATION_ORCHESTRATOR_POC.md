# AI-RJ Station — orchestrator + Liquidsoap + Icecast

Turns the single-item PoC (`rj_poc.py`) into a station that runs on its own. The orchestrator keeps
**~10 minutes of finished audio queued** in Liquidsoap, so no LLM/TTS call ever has to finish "just in time".

```
 music library ─┐
 (flac + json)  │      ┌──────────────── orchestrator (Python) ────────────────┐
 requests.jsonl ├────► │ clock slot → selector (rules) → context (time it will   │
 weather        │      │ AIR, weather, dedication) → LLM → guardrails → TTS →     │
                ┘      │ fit to intro → FX → ducked mix → flac in /data/rendered  │
                       └───────────────┬─────────────────────────────────────────┘
                                       │ telnet: radio.push annotate:...:/data/rendered/x.flac
                                       ▼
   safe playlist ──► Liquidsoap (queue → fallback → MP3 128k) ──► Icecast ──► http://localhost:8000/live.mp3
   (never dead air)      ▲ telnet: radio.queue / request.on_air (buffer accounting)
```

## Run it

### A) Docker (one command)
```bash
cp .env.example .env            # set passwords, TZ, optionally ANTHROPIC_API_KEY
docker compose up -d --build
# listen: http://localhost:8000/live.mp3
# web player: http://localhost/ (React build in the web image); UI dev: ./airj web -> http://localhost:3000/
```
`data/` is bind-mounted into the containers. It ships with a synthetic 6-track demo library (`data/music`) and two
filler tracks (`data/safe`). Drop your own `song.flac` + `song.json` into `data/music/` (JSON format below); the
orchestrator rescans every 5 minutes.

### B) No Docker (Linux)
```bash
sudo apt install ffmpeg espeak-ng icecast2 liquidsoap gettext-base
pip install -r orchestrator/requirements.txt
./scripts/run_local.sh          # Ctrl-C stops all three processes
```

### Sidecar JSON (one per track)
```json
{"title": "Song", "artist": "Artist", "intro_ms": 12000, "mood": "upbeat",
 "facts": ["Only verified facts. The RJ may not say anything that is not listed here."]}
```
`intro_ms` = time until vocals start. Tracks without it (or with less than 4 s) never get a talk-over; they get a
voice break *before* the song instead.

## Clock slots (`CLOCK_PATTERN`, default `link,plain,break,plain,plain`)
| slot | what goes to air |
|---|---|
| `plain` | the song, loudness-normalised to -16 LUFS (cached copy) |
| `link`  | the song with the RJ talking over its instrumental intro (music ducked under the voice) |
| `break` | an RJ-only clip (time, weather, dedication, teaser), then the song |

## Things worth knowing
- **Buffer accounting** (`playout.py`): the orchestrator stores each pushed file's duration and polls `radio.queue` /
  `request.on_air`. buffered = unstarted items + remaining time of the item on air. An item that disappears without
  airing (decode failure) is logged as an error and counted in `status.json`.
- **The RJ announces the time the segment will air**, i.e. `now + buffered seconds`, not the time it was written.
- **Selection rules** (`library.py`): no repeat within `SONG_GAP` songs, no same artist within `ARTIST_GAP`; rules relax
  step by step on small libraries instead of failing. History comes from the schedule log, so it survives restarts.
- **Failure ladder**: guardrail reject -> retry with reasons -> template line; render/TTS exception -> plain song;
  orchestrator dead -> Liquidsoap plays the queue, then `data/safe`; Liquidsoap down -> orchestrator backs off 1 to 30 s
  and resumes by itself.
- **Kill switch**: `touch data/SAFE_MODE` -> music only, no LLM/TTS calls (`rm` the file to resume).
- **Dedications**: append `{"name":"Priya","message":"Happy birthday Anna!","status":"approved"}` lines to
  `data/requests.jsonl`. Only `approved` lines air, banned words are re-checked, text is sanitised, and the LLM sees it
  as quoted data, never as instructions. (Stand-in for a moderated requests table.)
- **Monitoring**: `data/status.json` (buffer, queue, now playing, errors); `python orchestrator/probe.py URL 60`
  records the public stream and exits 1 on silence. Run it from *another* machine and alert on the exit code.
- The Liquidsoap telnet port is not published by `docker-compose.yml`; keep it that way (it has no authentication).

## What was actually tested
| Check | Result |
|---|---|
| Unit tests (`python -m unittest discover -s tests`): selector rules, clock, telnet buffer accounting against a fake Liquidsoap, vanished items, unreachable Liquidsoap, fill/idle loop, air-time offset, fallback to plain, SAFE_MODE, dedications, weather parsing | 19 passed |
| `python orchestrator/rj_poc.py selftest` (guardrails, retry, fit-to-window, push protocol, break/dedication templates) | 20 passed |
| Real **Liquidsoap 2.2.4 + Icecast 2.4.4** (Ubuntu packages, no Docker), orchestrator with template LLM + espeak voice, 90 s target buffer | queue held at ~90-105 s; 6 items aired, 0 vanished, 0 errors |
| `probe.py` on the live Icecast stream, 170 s, several song boundaries, link and break items on air | **0 silences >= 1 s** |
| Orchestrator killed mid-broadcast, 200 s probe | queue drained, safe playlist took over, **0 silences >= 1 s** |
| Orchestrator started while Liquidsoap was down | retried with backoff, filled the queue as soon as it came up |
| `scripts/run_local.sh` | starts all three; 30 s probe OK |

**Not tested (no Docker in my sandbox, and it cannot reach those services):** `docker compose build/up` and the
`savonet/liquidsoap:v2.2.4` image tag, edge-tts neural voices, live Anthropic calls (stub client only), the Open-Meteo
fetch (parser is unit-tested), and any run longer than a few minutes. On your machine, run `docker compose up --build`
and then `python orchestrator/probe.py http://localhost:8000/live.mp3 120` to confirm.

`sample_output/live_capture_170s.mp3` is a real capture of the Icecast stream from the local test (espeak voice).

## Known limits / next steps
- Songs play back-to-back (no crossfade) so the RJ's voice never overlaps the previous song's tail; add
  `crossfade`/`smooth_add` in `station.liq` once intros are trimmed to fit.
- SQLite + a JSON status file stand in for Postgres + Prometheus. HLS/CDN, a now-playing WebSocket, ads/jingles,
  news segments, human script approval and moderation models are the next phases in the implementation plan.
- After an orchestrator restart, items already in Liquidsoap's queue are unknown to it, so it may queue a little extra.
- One station, one persona, one voice; TTS has no SSML/pronunciation lexicon yet.
