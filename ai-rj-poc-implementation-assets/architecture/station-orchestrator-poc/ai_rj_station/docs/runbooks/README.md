# AI-RJ operations runbooks

| Situation | Runbook |
|---|---|
| Paged / starting an on-call shift | [on-call.md](on-call.md) |
| Dead air, silence, emergency jingle on air, low buffer | [dead-air.md](dead-air.md) |
| Force music-only / pull the AI host off air | [safe-mode.md](safe-mode.md) |
| Playout node or Liquidsoap failure, standby takeover | [failover.md](failover.md) |
| Data loss, bad migration, restore drill | [restore.md](restore.md) |
| Password / token / API-key rotation | [secret-rotation.md](secret-rotation.md) |
| Shipping a new version, rolling back | [release-rollback.md](release-rollback.md) |
| Cutover to a client's air chain, go-live rollback | [go-live.md](go-live.md) |
| Live studio feed stops, automatic AI-RJ takeover | [takeover.md](takeover.md) |
| Tamil talk sounds wrong (script, names, numbers, premium voice) | [tamil-voice.md](tamil-voice.md) |

The commands assume the Docker Compose deployment, run from the station directory
(`ai_rj_station/`). The Kubernetes equivalent is given where it differs (namespace `ai-rj`).

## Liquidsoap control reference

The telnet port 1234 has no authentication. It is never published: reach it from inside the
network.

```bash
# compose: the orchestrator image has python3, which works as a telnet client
docker compose exec orchestrator python3 - <<'PY'
import socket, sys
s = socket.create_connection(("liquidsoap", 1234), timeout=5)
s.sendall(b"airj.status\nquit\n"); print(s.recv(65536).decode())
PY
# k8s
kubectl -n ai-rj exec deploy/orchestrator -- python3 -c "import socket;s=socket.create_connection(('liquidsoap',1234),5);s.sendall(b'airj.status\nquit\n');print(s.recv(65536).decode())"
```

| Command | Effect |
|---|---|
| `airj.status` | role, safe mode, emergency, live dump state, delay, harbor, client feed |
| `airj.safe_mode on\|off` | Skip the orchestrator queue at the next track boundary: plays client feed, or the safe playlist |
| `airj.emergency on\|off` | Force the emergency rotation (station-ID jingle, then safe songs) right now |
| `airj.skip` (or the built-in `radio.skip`) | Skip the current orchestrator queue item |
| `airj.dump` / `airj.rearm` | Broadcast-delay dump button for the live input / allow live again |
| `live.stop` | Built-in harbor command: disconnect the current live source |
| `radio.push <uri>`, `radio.queue`, `urgent.push <uri>`, `request.on_air` | Orchestrator queue API (normally automatic) |

The admin API (`/api/admin/safe-mode`, `/api/admin/skip`, `/api/admin/urgent`) works one level
up: it writes command or flag files under `/data` that the orchestrator acts on, and audits them.
Prefer it for normal operations. Use the telnet commands when the orchestrator or the API is the
problem.

## Playout chain (station.liq)

Priority, highest first: live harbor input (with broadcast delay), then `urgent` queue, then
`radio` queue, then the optional client programme feed, then the safe playlist. A blank detector
sits on top: after `BLANK_MAX_S` (5 s) of silence, the emergency rotation plays. `mksafe` is the
last resort. Then normalize, a compressor and a -1 dBFS limiter. Every item that starts on air is
POSTed to `http://api:8080/internal/now-playing` from a background thread, so an API outage never
touches the audio.

### Live input, broadcast delay and dump (ENG-084 / ENG-085)
- Presenter or caller software (BUTT, Mixxx, OBS + Icecast output) connects as an Icecast source to
  `harbor:8005`, mount `/live`, user `source`, password `HARBOR_PASSWORD`. In compose the port
  is bound to 127.0.0.1. Set `HARBOR_BIND=0.0.0.0` and firewall it to the studio IP to use it remotely.
- Live audio airs `BROADCAST_DELAY_S` (default 7 s) late, through `buffer()`. It takes over from
  programming as soon as the buffer is full, and hands back when the source disconnects or stays
  silent for 10 s.
- **Dump**: `airj.dump` cuts the delayed live audio off air at once. While dumped, a dummy output
  drains the delay buffer in real time, so the dumped seconds are thrown away. Then run `live.stop`
  to drop the caller. Wait at least `BROADCAST_DELAY_S` before `airj.rearm`.
- *Unverified*: buffer clocking and draining have not been exercised on a real Liquidsoap 2.2.4.
  Test a dump in staging before relying on it. If `buffer()` causes clock errors, set
  `BROADCAST_DELAY_S=0` (live goes direct; dump still cuts it immediately, but anything already
  said has aired). The robust production alternative is a hardware or software delay unit
  (for example a StereoTool/Breakaway profanity delay) in front of the harbor.

### Client programme feed (keeps the existing FM flow)
- Pull: set `CLIENT_FEED_URL` (an Icecast/HTTP stream of the client's FM programme). Push: set
  `CLIENT_HARBOR_ENABLED=true` and have the client's encoder connect to mount `/client` on the
  harbor (password `CLIENT_HARBOR_PASSWORD`, default `HARBOR_PASSWORD`).
- The feed airs when the orchestrator queue is empty (AI pipeline down or behind), before the
  safe playlist. It also airs in safe mode. The AI programme takes over again as soon as the queue
  has audio. With a feed configured, the chain switches without waiting for track ends (a relay has
  none), so a safe-playlist song may be cut when the queue refills.
- With neither variable set, the chain behaves exactly as before.

### Codecs and HLS (ENG-090 / ENG-091)
- Mounts: `/live.mp3` (MP3 128 kbps) and `/live.aac` (AAC-LC 64 kbps ADTS via `%ffmpeg`).
  Disable AAC with `AAC_ENABLED=false`.
- **HE-AAC** (48 kbps) needs `libfdk_aac`, which the official `savonet/liquidsoap` image does not
  include for licensing reasons. To get it, build a custom image with fdk-aac (or use
  `%fdkaac(aot="mpeg4_he_aac_v2", bitrate=48)`), then change the AAC encoder line in
  `station.liq`. Until then AAC-LC 64 kbps plays on every mobile platform.
- HLS: `output.file.hls` writes `live.m3u8` plus 4 s AAC/MPEG-TS segments to `HLS_DIR` (`/hls`,
  a shared volume). nginx serves them at `/hls/live.m3u8` with CDN-friendly headers: the playlist
  is not cached, segments are immutable. Set `HLS_DIR=` (empty) to turn HLS off.
- **CDN**: point CloudFront, Cloudflare or Fastly at the web origin. Cache `/hls/*` and respect
  origin headers. Bypass the cache for `/live.*` (endless responses), `/api/*` and `/ws/*`. HLS
  listeners ride out a short Icecast outage on cached segments. Bandwidth: 1,000 listeners ×
  128 kbps ≈ 128 Mbit/s ≈ 57 GB/h. The 64 kbps AAC mount halves that.

### Object storage (ENG-098)
`docker compose --profile storage up -d` starts MinIO (S3 API on 127.0.0.1:9000, console on
:9001). Buckets `airj-media` (versioned), `airj-rendered` and `airj-backups` (30-day expiry) are
created by `minio-init`. Today:
- backups can go off-site with `BACKUP_S3_URI` (needs `mc` or `aws` in the backup image).
- music and rendered segments are still read from the local `/data` volume. Liquidsoap plays local
  paths, so production keeps a local SSD cache synced from the bucket (for example
  `mc mirror --watch local/airj-media /data/music`, or rclone mount with VFS cache). Have the
  orchestrator upload rendered segments after QA. Neither sync is implemented in code yet.
