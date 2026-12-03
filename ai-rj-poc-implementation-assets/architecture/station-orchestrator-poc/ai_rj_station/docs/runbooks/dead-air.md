# Incident: dead air, silence or emergency jingle on air

**Goal: sound on air within 2 minutes. Find the root cause afterwards.**

## 1. What do listeners hear? (30 s)
```bash
docker compose exec orchestrator python3 probe.py http://icecast:8000/live.mp3 15
curl -s http://localhost:8000/status-json.xsl | python3 -m json.tool | grep -E 'listenurl|listeners|title'
```

| You hear / see | Meaning | Go to |
|---|---|---|
| Nothing, and the connection is refused | Icecast down | 2a |
| Connects, but mount `/live.mp3` is missing, or listeners are on `/standby.mp3` | Primary Liquidsoap is not pushing | 2b |
| Station-ID jingle alternating with filler songs | Blank detector tripped: the programmed chain was silent for 5 s or more | 2c |
| Safe-playlist music only, no RJ | Orchestrator queue is empty | 2d |
| Real silence on a connected stream | Shouldn't happen (blank guard plus mksafe). Treat as 2b | 2b |

## 2a. Icecast down
```bash
docker compose ps icecast && docker compose logs --tail 50 icecast
docker compose restart icecast        # Liquidsoap reconnects by itself
```
On k8s: `kubectl -n ai-rj rollout restart deploy/icecast`. HLS listeners keep playing from the
CDN while Icecast restarts.

## 2b. Liquidsoap not pushing
```bash
docker compose logs --tail 100 liquidsoap     # look for script errors, "Connection refused", password errors
docker compose restart liquidsoap
```
- A `401`/auth error means `ICECAST_SOURCE_PASSWORD` differs between Icecast and Liquidsoap. See
  [secret-rotation.md](secret-rotation.md).
- A script error right after a deploy means roll back `station.liq`
  ([release-rollback.md](release-rollback.md)).
- If the standby is running (`--profile ha`), listeners are already on it. See [failover.md](failover.md).

## 2c. Emergency rotation playing
The programmed chain went silent: a silent rendered file, a broken file, or a silent client feed.
1. `docker compose logs --since 10m liquidsoap | grep -E "ON AIR|blank"` shows what was on air.
2. Skip the offending item: `airj.skip` (see README for the telnet snippet). The guard hands back
   as soon as there is sound.
3. If it repeats, turn on `airj.safe_mode on` and check the newest files in `data/rendered/` with
   `ffmpeg -i <file> -af silencedetect=n=-45dB:d=2 -f null -`.
4. Missing jingles (`data/jingles/` empty) only mean the rotation is filler songs alone. Run
   `python3 scripts/make_station_assets.py` to recreate them.

## 2d. Queue empty (safe playlist only)
```bash
docker compose logs --since 15m orchestrator | tail -50
cat data/status.json            # buffered_s, errors, liquidsoap_reachable, updated
```
- `liquidsoap_reachable: false`: the orchestrator cannot reach telnet. Check the network and the
  Liquidsoap container.
- Repeated render errors (LLM, TTS, ffmpeg) or a disk-full error (`df -h`): fix the cause, or
  leave the station in safe mode ([safe-mode.md](safe-mode.md)).
- A stale `updated` (orchestrator stuck): `docker compose restart orchestrator`. Audio is not
  affected. The safe playlist covers the gap.

## 3. Afterwards
- Note the minutes of dead air (probe metrics) for the weekly dead-air report (target 0).
- File the root cause. If a file got past QA with silence, add it as a regression case.
