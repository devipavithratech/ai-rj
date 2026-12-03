# Integrating the AI-RJ station with a broadcaster's air chain (AIRJ-129)

How the AI-RJ station connects to a client's studio, streaming server and FM transmitter. The
client-facing questions are in [INTEGRATION_QUESTIONNAIRE.md](INTEGRATION_QUESTIONNAIRE.md);
deployment steps are in [../DEPLOYMENT.md](../DEPLOYMENT.md); the cutover is in
[runbooks/go-live.md](runbooks/go-live.md).

## 1. Integration mode

> **Provisional recommendation: Mode B** (we are the on-air chain; the RJ studio feeds our live
> input). **Status: pending client answers ([INTEGRATION_QUESTIONNAIRE.md](INTEGRATION_QUESTIONNAIRE.md)).**
> Modes A and C remain alternatives. The station runs Mode C today.

| Mode | Summary | Repo support today | Main gaps (not supported yet) |
|---|---|---|---|
| **A** | Our output feeds the client's playout as a network source | Client pulls `/live.mp3`, `/live.aac` (Icecast :8000, or via web :80) or `/hls/live.m3u8` | Pushing into the client's Shoutcast/Icecast; sound-card/AoIP output; now-playing or RDS out to their playout |
| **B** (recommended) | AI-RJ is the programme source; the studio encoder pushes to our harbor and wins over AI programming | Harbor `live` mount on 8005 (`HARBOR_ENABLED`), broadcast delay + dump/rearm, fallback after 10 s silence, optional `client` mount (`CLIENT_HARBOR_ENABLED`), automatic takeover (see [runbooks/takeover.md](runbooks/takeover.md)) | Direct AoIP/sound-card I/O; RDS output; grid import from the client's scheduler |
| **C** (current) | Mirror/relay: we read the client's public stream (`CLIENT_FEED_URL`) | `MUSIC_SOURCE=mirror`, console switch Live stream / On air (`listener_source`), Liquidsoap `airj.relay on\|off`, `RELAY_DEFAULT` | Following anything other than ICY stream titles; putting the AI RJ on the client's FM |

Why B: one system decides what airs (no timing clashes between two automation systems), live
presenters always take priority, and the existing safety chain (delay/dump, blank detection,
emergency rotation, safe playlist, loudness hardening, standby playout) covers the whole air
output. Its cost is that the station server becomes part of the on-air chain, and the transmitter
site must receive our stream (questionnaire section 5).

## 2. Architecture

```mermaid
flowchart LR
  subgraph Client["Client studio / network"]
    MIC["Studio console<br/>(RJ mic + music)"]
    ENC["Studio encoder<br/>(Icecast source)"]
    CSTREAM["Client Shoutcast / Icecast<br/>(existing public stream)"]
    TX["STL -> processor -> FM transmitter"]
    MIC --> ENC
  end

  subgraph Station["AI-RJ station server (docker-compose.yml or k8s/)"]
    ORCH["orchestrator<br/>(scheduling, script, TTS, mix)"]
    LS["liquidsoap<br/>(station.liq playout)"]
    IC["icecast :8000<br/>/live.mp3 /live.aac"]
    WEB["web (nginx) :80<br/>player, admin, /hls/"]
    API["api :8080<br/>(FastAPI, admin + now-playing)"]
    PG[("postgres")]
    RD[("redis")]
    ORCH -- "telnet 1234 (internal)<br/>radio.push, airj.relay" --> LS
    API -- "telnet 1234 (internal)" --> LS
    LS -- "POST /internal/now-playing" --> API
    LS --> IC
    LS -- "HLS segments" --> WEB
    IC --> WEB
    ORCH --- PG
    API --- PG
    ORCH --- RD
    API --- RD
  end

  ENC -- "Mode B: harbor :8005<br/>mount /live (or /client)" --> LS
  CSTREAM -- "Mode C: CLIENT_FEED_URL<br/>(titles -> orchestrator, audio -> relay)" --> ORCH
  CSTREAM -. "Mode C relay" .-> LS
  IC -- "Mode A: client playout pulls stream" --> CPLAY["Client playout"]
  IC -- "Mode B: stream decoder at TX site" --> TX
  WEB --> LIS["Online listeners"]
  IC --> LIS
```

## 3. Signal flow

### Mode B (recommended): studio -> AI-RJ -> streaming / FM

1. The RJ studio mix goes into the studio encoder.
2. The encoder connects as an Icecast source to the station server: port **8005**, mount
   **`/live`**, user `source`, password from `HARBOR_PASSWORD`.
3. Liquidsoap (`liquidsoap/station.liq`) holds the live audio for `BROADCAST_DELAY_S` (default 7 s)
   and then puts it on air, above everything else. `airj.dump` cuts the delayed audio before it airs;
   `airj.rearm` allows live again.
4. When the encoder disconnects, or sends 10 s of silence, Liquidsoap falls back to programming:
   `urgent` queue -> `radio` queue (AI RJ links, songs, breaks from the orchestrator) -> optional
   client feed -> safe playlist -> emergency jingles. For the automatic AI-RJ takeover, see
   [runbooks/takeover.md](runbooks/takeover.md).
5. Output passes through loudness hardening (`AUDIO_HARDENING`, target `LOUDNESS_TARGET_LUFS`) and
   is pushed to Icecast as `/live.mp3` (MP3 128 kbps) and `/live.aac` (AAC-LC 64 kbps,
   `AAC_ENABLED`), and written as HLS to `HLS_DIR` (served by `web` at `/hls/live.m3u8`).
6. Online listeners use the web player or the Icecast mounts. The FM path takes the Icecast stream
   to the transmitter site through the client's STL or a stream decoder (client equipment; direct
   AoIP/sound-card output is not supported yet).

### Mode A: AI-RJ -> client playout -> client chain

Steps 4-5 as above produce `/live.mp3` and `/live.aac`; the client's playout pulls one of them as
a network source for the hours the AI RJ covers. Everything after that is the client's existing
chain.

### Mode C (current): client stream -> AI-RJ -> our listeners

1. `CLIENT_FEED_URL` is the client's Shoutcast/Icecast stream. With `MUSIC_SOURCE=mirror` the
   orchestrator reads its ICY `StreamTitle` (`orchestrator/feed.py`, `LiveSignal`): an RJ title or a
   long empty title means "RJ talking", an `Artist - Title` means "song".
2. Liquidsoap relays the same stream to our listeners while the admin On air tab switch
   **"Listeners & RJ see: Live stream | On air"** is on **Live stream** (setting `listener_source`,
   `POST /api/admin/onair/source`, Liquidsoap telnet `airj.relay on|off`; start-up value
   `RELAY_DEFAULT=true`).
3. On **On air**, listeners hear our own station: our AI RJ talks when the live RJ talks, and one
   of our local songs (`MUSIC_HOST_DIR`) plays when the live stream plays a song.
4. If the live stream drops, Liquidsoap falls back to our station. The harbor live input (Mode B)
   still has priority over both.

Related: `MUSIC_SOURCE=feed` relays `CLIENT_FEED_URL` as the station's music and inserts AI RJ
breaks (`FEED_BREAK_EVERY_S`); `library` and `select` do not use the client stream.

## 4. Settings per mode

All names are in `.env.example` (values are never documented here; see the secrets section of
[../DEPLOYMENT.md](../DEPLOYMENT.md)).

| Setting | A | B | C |
|---|---|---|---|
| `MUSIC_SOURCE` | `library` (or `select`) | `library` (or `select`) | `mirror` |
| `CLIENT_FEED_URL` | - | optional (fallback feed before the safe playlist) | required |
| `RELAY_DEFAULT` | - | - | `true` (listeners hear the live stream at start-up) |
| `HARBOR_ENABLED` | optional | `true` | optional |
| `HARBOR_PASSWORD` | - | secret, shared with the studio | - |
| `HARBOR_BIND` | `127.0.0.1` | `0.0.0.0` + firewall to the studio IP | `127.0.0.1` |
| `BROADCAST_DELAY_S` | - | `7.` (default) | - |
| `CLIENT_HARBOR_ENABLED` | - | optional (`/client` mount) | - |
| `PUBLIC_URL`, `PUBLIC_HOSTNAME` | set | set | set |

## 5. Client checklist

Before the shadow test:
- [ ] Questionnaire returned and the mode agreed ([INTEGRATION_QUESTIONNAIRE.md](INTEGRATION_QUESTIONNAIRE.md), section 12).
- [ ] Studio public IP (or VPN) agreed; harbor port 8005 opened only to it (Mode B).
- [ ] Studio encoder can send to an Icecast host/port/mount with a password (Mode B).
- [ ] Harbor password exchanged by the agreed secure method (never by email or in this repo).
- [ ] Client stream URL confirmed, sends `Artist - Title` metadata and an RJ title during talk (Mode C).
- [ ] Transmitter site can receive our stream, or the STL plan is agreed (Mode B).
- [ ] Program grid export received and converted into our schedule (Programs tab).
- [ ] Music library copy or share access received, licences confirmed.
- [ ] RDS / now-playing expectations agreed (RDS output is not supported yet).
- [ ] Shadow-test window, sign-off people and the switch-back procedure agreed (questionnaire section 11).

Then follow [runbooks/go-live.md](runbooks/go-live.md).
