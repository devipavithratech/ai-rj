# AI Radio Jockey (AI-RJ) — Detailed Implementation Plan

**Version:** 1.0 | **Date:** 24 Sep 2026 | **Audience:** Tech lead / architect / dev team

---

## 1. What We Are Building

An **AI Radio Jockey** is a software-driven radio host that runs a 24×7 internet radio station: it picks and sequences music, talks between songs in a consistent persona (intros, back-announcements, weather, news, trivia, dedications), reacts to time of day and listener input, and streams everything as a continuous, broadcast-quality audio stream.

Think of it as **three products in one**:

| Layer | Analogy | What it does |
|---|---|---|
| **Programming brain** | Station programmer + RJ writer | Decides *what plays next* and *what the RJ says* |
| **Voice** | The RJ's mouth | Turns script into expressive speech (TTS), optionally listens to callers (ASR) |
| **Broadcast engine** | Studio console + transmitter | Mixes voice over music, ducks levels, crossfades, never lets dead air happen, streams to listeners |

### 1.1 Goals

- 24×7 unattended operation with **zero dead air** (fallback at every layer).
- A believable, consistent **RJ persona** (name, language, humour, catchphrases, mood by daypart).
- **Grounded** talk: facts (song, artist, news, weather) come from data sources, never hallucinated.
- Optional **listener interaction**: song requests, dedications, voice notes, live call-in.
- Web + mobile player with now-playing metadata, plus an admin console for control.

### 1.2 Non-Goals (v1)

- Real-time cloning of a real, named RJ's voice without written consent (legal/ethical risk).
- Music generation. v1 plays **licensed** catalog music.
- Terrestrial FM transmission (internet streaming only; FM simulcast is a later licensing topic).

### 1.3 Key Design Principle — *Pre-render, Don't Real-time*

Radio is a **queue problem, not a chat problem.** The RJ's talk for the next song does not need to be generated in the 200 ms before the song ends. The orchestrator stays **10–15 minutes ahead of air**: it plans the schedule, writes scripts, synthesises audio, mixes voice-over-intro, and pushes finished files into the playout queue. This gives us:

- Tolerance to LLM/TTS latency spikes and outages (we have a 10-minute cushion).
- Simple, reliable playout (Liquidsoap just plays files).
- Chance to run **QA/moderation on every script before it airs**.

Only **live interaction** (call-in, real-time chat) needs the low-latency streaming pipeline (Section 9).

---

## 2. High-Level Architecture

```
                         +---------------------------+
   Data Sources          |     CONTENT SERVICES      |
 +----------------+      |  Music catalog (DB+files) |
 | News RSS/APIs  |----->|  Metadata (MusicBrainz)   |
 | Weather API    |      |  News/Weather/Trivia      |
 | Trivia / facts |      |  Listener requests        |
 | Listener input |      +-------------+-------------+
 +----------------+                    |
                                       v
 +-----------------------------------------------------------+
 |                 ORCHESTRATOR (Python / FastAPI)           |
 |  Scheduler (clock) -> Rundown Builder -> Script Writer    |
 |  (LLM) -> Guardrails/Moderation -> TTS -> Mixer (ffmpeg)  |
 |            ^ Redis queue / Postgres state ^               |
 +---------------------------+-------------------------------+
                             | push finished segments
                             v
 +-----------------------------------------------------------+
 |        PLAYOUT ENGINE: Liquidsoap (request.queue)         |
 |   queue -> crossfade -> loudness normalise -> fallback    |
 |   (safe playlist / emergency jingle if queue empty)       |
 +---------------------------+-------------------------------+
                             |
              +--------------+---------------+
              v                              v
        Icecast (MP3/AAC)             HLS packager (fMP4/AAC)
              |                              |
              +---------- CDN / Nginx -------+
                             |
        +--------------------+---------------------+
        v                    v                     v
   Web player          Mobile app            3rd-party
   (React)          (Flutter/Android)        (TuneIn, etc.)

 Live interaction path (optional, Phase 3):
 Listener voice/WebRTC/SIP -> ASR (streaming) -> LLM -> TTS (streaming)
 -> injected into playout via a harbor input / live source
```

### 2.1 Components and Recommended Tech

| Concern | Recommended (default) | Alternatives |
|---|---|---|
| Orchestrator | **Python 3.12 + FastAPI + asyncio**, Celery/Arq workers | Node.js/NestJS, Go |
| State / queue | **PostgreSQL 16 + Redis 7** | RabbitMQ, NATS |
| LLM (script writer) | Hosted frontier LLM API with structured JSON output | Self-hosted Llama / Qwen / Gemma class model via vLLM |
| TTS (voice) | Managed neural TTS (see 5.2) | Self-hosted open-source TTS on GPU |
| ASR (listener voice) | **Whisper-family** (faster-whisper) or a managed streaming ASR | Deepgram, Google STT, Azure STT |
| Playout engine | **Liquidsoap 2.x** | AzuraCast (turnkey, wraps Liquidsoap + Icecast), ffmpeg loops |
| Streaming server | **Icecast 2.4** + HLS output | Shoutcast, nginx-rtmp (not ideal for audio-only) |
| Audio processing | **ffmpeg**, `pyloudnorm`, `librosa` | SoX |
| Frontend | React + Vite (web), Flutter or Kotlin (mobile) | Next.js |
| Realtime (live path) | **LiveKit** or Pipecat for WebRTC voice agents | Twilio/Exotel SIP for phone call-in |
| Observability | Prometheus + Grafana + Loki, Sentry | Datadog |
| Deployment | Docker Compose (MVP) -> Kubernetes | Nomad |

> **Tip:** For a fast MVP, run **AzuraCast** (Icecast + Liquidsoap + web admin + API) and have the orchestrator only *upload/queue* segments through its API. Migrate to hand-written Liquidsoap when you need finer control.

---

## 3. Persona and Programming Design (before any code)

The RJ is a **product**, so define it like one. Produce a *Persona Bible* (1–2 pages) that becomes the system prompt.

### 3.1 Persona Bible Template

| Field | Example |
|---|---|
| Name / on-air handle | "RJ Nila" |
| Language(s) | Tamil + English mix ("Tanglish"), or Hindi/English, or pure English |
| Voice character | Warm, upbeat, slightly cheeky; 25–30 years old |
| Daypart moods | Morning: energetic; Afternoon: light; Evening drive: peppy; Night: mellow |
| Catchphrases | 3–5 sign-off/intro lines (rotate, don't repeat within 2 hours) |
| Taboos | Politics endorsement, religion debate, medical/financial advice, naming real private persons, profanity |
| Knowledge boundaries | Only talks about facts supplied in context; says "I'm not sure" otherwise |
| Disclosure | Identifies as an AI host on the station page and periodically on-air |

### 3.2 Station Clock (Format Clock)

Real stations use a *clock hour*. Encode it as config, not code:

```yaml
# clock_morning.yaml — one hour template
hour:
  - {type: jingle,  id: station_id}            # 0:00  ~5s
  - {type: music,   slot: A}                   # 0:05  ~4m
  - {type: rj_link, kind: intro_next}          # talk-over the intro of next song
  - {type: music,   slot: A}
  - {type: music,   slot: B}
  - {type: rj_break, kind: weather_time}       # ~30s
  - {type: music,   slot: B}
  - {type: ad_or_promo, pool: house_promos}    # ~20s
  - {type: music,   slot: C}
  - {type: rj_break, kind: news_brief}         # ~60s, only at :00 and :30
  - {type: music,   slot: A}
  - {type: rj_break, kind: dedication}         # only if requests exist
  - {type: music,   slot: B}
```

Slots `A/B/C` refer to music categories (e.g., A = current hits, B = recent favourites, C = old classics) with rules for **artist separation (≥ 60 min), song separation (≥ 4 h), tempo/energy flow, language mix, explicit-content flag by daypart.**

### 3.3 Segment Types

| Segment | Length | Data needed | Notes |
|---|---|---|---|
| Station ID / jingle | 3–8 s | Pre-recorded audio | Not TTS; use a produced asset |
| Song intro (talk-over) | 8–15 s | Song title, artist, trivia, mood | Voice **over the instrumental intro** (ramp) |
| Back-announce | 5–10 s | Previous + next song | Voice over the **outro** or between songs |
| Time & weather | 20–40 s | Weather API, local time | Fresh each time |
| News brief | 45–90 s | 3–5 RSS headlines, summarised | Neutral tone, cite source name |
| Dedication / request | 15–30 s | Listener name (moderated), song | Highest engagement |
| Trivia / "on this day" | 20–40 s | Verified fact list | Retrieved, not generated |
| Long-form show segment | 3–10 min | Topic pack | Phase 4 |

---

## 4. Data Model (PostgreSQL)

```sql
-- Music library
CREATE TABLE tracks (
  id              BIGSERIAL PRIMARY KEY,
  title           TEXT NOT NULL,
  artist          TEXT NOT NULL,
  album           TEXT,
  language        TEXT,                 -- 'ta','hi','en'
  genre           TEXT[],
  bpm             REAL,
  energy          REAL,                 -- 0..1 (computed by analysis)
  valence         REAL,                 -- 0..1 mood
  explicit        BOOLEAN DEFAULT FALSE,
  duration_ms     INT NOT NULL,
  intro_ms        INT,                  -- vocal start point (for talk-over)
  outro_ms        INT,                  -- where fade/vocal ends
  file_path       TEXT NOT NULL,
  lufs            REAL,                 -- integrated loudness
  mbid            UUID,                 -- MusicBrainz id
  license_ref     TEXT NOT NULL,        -- licence/contract reference
  facts           JSONB,                -- curated trivia [{fact, source_url}]
  active          BOOLEAN DEFAULT TRUE
);

-- What has aired (for separation rules + analytics)
CREATE TABLE play_log (
  id          BIGSERIAL PRIMARY KEY,
  aired_at    TIMESTAMPTZ NOT NULL,
  kind        TEXT NOT NULL,            -- music|rj|jingle|ad
  track_id    BIGINT REFERENCES tracks(id),
  segment_id  BIGINT,
  duration_ms INT
);

-- Generated RJ segments
CREATE TABLE segments (
  id            BIGSERIAL PRIMARY KEY,
  kind          TEXT NOT NULL,
  script_text   TEXT NOT NULL,
  ssml          TEXT,
  context_json  JSONB NOT NULL,         -- exact data given to the LLM (audit)
  audio_path    TEXT,
  status        TEXT NOT NULL,          -- draft|approved|rejected|rendered|aired
  moderation    JSONB,                  -- scores, flags
  llm_model     TEXT, tts_voice TEXT,
  created_at    TIMESTAMPTZ DEFAULT now()
);

-- Listener input
CREATE TABLE listener_requests (
  id           BIGSERIAL PRIMARY KEY,
  channel      TEXT,                    -- web|whatsapp|voice
  display_name TEXT,
  message      TEXT,
  audio_path   TEXT,
  track_id     BIGINT REFERENCES tracks(id),
  status       TEXT DEFAULT 'pending',  -- pending|approved|rejected|aired
  moderation   JSONB,
  created_at   TIMESTAMPTZ DEFAULT now()
);

CREATE INDEX ON play_log (aired_at DESC);
CREATE INDEX ON tracks USING GIN (genre);
```

**Track analysis pipeline (on ingest):** ffmpeg loudnorm measurement -> `librosa` for BPM/energy -> intro/outro detection (energy + silence + optional vocal-activity detection with a source-separation or VAD model) -> MusicBrainz lookup for metadata -> curated `facts`.

---

## 5. The Brain — Script Generation

### 5.1 Grounded Generation Pipeline

```
[Rundown slot] -> [Context Builder] -> [LLM w/ Persona + JSON schema]
      -> [Rule checks] -> [Moderation model] -> [Fact-check vs context]
      -> [Approve | Regenerate (max 3) | Fallback template]
```

**Context Builder** assembles only verified facts:

```json
{
  "daypart": "morning",
  "local_time": "07:42",
  "weather": {"temp_c": 29, "summary": "partly cloudy", "rain_chance": 20},
  "prev_track": {"title": "...", "artist": "..."},
  "next_track": {"title": "...", "artist": "...", "facts": ["Released in 2003", "..."]},
  "recent_rj_lines": ["<last 5 things RJ said, to avoid repetition>"],
  "listener_dedication": {"name": "Priya", "message": "Happy birthday Anna!"},
  "max_words": 45
}
```

**System prompt skeleton:**

```text
You are RJ Nila, an AI radio host for "<Station Name>".
PERSONA: <paste persona bible>
RULES:
1. Use ONLY facts in CONTEXT. If a fact is not in CONTEXT, do not state it.
2. Never invent quotes, chart positions, release years, or news.
3. Keep to max_words. Spoken style: short sentences, contractions, no lists.
4. Do not repeat phrases from recent_rj_lines.
5. No politics endorsements, medical/financial advice, or profanity.
6. Output valid JSON matching the schema. No markdown.
SCHEMA: {"text": str, "emotion": "excited|warm|calm|playful", "pace": "slow|normal|fast",
         "pauses_after_ms": [int], "used_facts": [str]}
```

The `used_facts` field lets the fact-checker verify every claim maps to a context item.

### 5.2 Choosing the LLM

| Criterion | Guidance |
|---|---|
| Latency | Script generation is off-air; 1–5 s is fine. Optimise for **quality and instruction-following**, not speed |
| Structured output | Use JSON-schema / tool-calling mode to guarantee parseable output |
| Multilingual | Test code-mixed scripts (e.g., Tamil-English) — quality varies a lot by model; run a blind listening test |
| Cost | ~150–300 output tokens per segment, ~40–60 segments/hour -> cheap; a mid-tier model is enough for most segments, reserve a stronger model for news/long-form |
| Self-host option | Needed only if data-residency or per-token cost matters at scale; use vLLM on a single 24–48 GB GPU for 7–14B class models |

**Anti-repetition:** keep a rolling window of the last N lines + n-gram overlap check; regenerate if similarity > 0.6. Maintain a catchphrase cooldown table.

### 5.3 Guardrails

1. **Input sanitisation** — listener messages are *untrusted data*. Strip instructions, wrap in delimiters, tell the LLM they are quoted content, never commands (prompt-injection defence).
2. **Moderation** — run a moderation classifier (hosted moderation API or an open toxicity model) on both listener text and generated script; block on hate, sexual, violence, self-harm, personal data (phone numbers, addresses).
3. **Blocklist / allowlist** — profanity list per language, politician/party names list -> route to neutral template.
4. **Fact check** — every entity/number in the script must appear in context (regex + NER check). Fail -> regenerate -> fallback to a **static template** ("That was {artist} with {title}.").
5. **Human-in-the-loop (optional)** — admin console shows next 30 minutes of scripts; operator can edit/reject. For news and dedications, require approval in the first launch month.
6. **Kill switch** — one API call flips station to "safe mode" (music + pre-recorded jingles only).

---

## 6. The Voice — Text-to-Speech

### 6.1 Options Compared

| Option | Pros | Cons | Fit |
|---|---|---|---|
| **Managed neural TTS** (cloud: Azure, Google, Amazon Polly, ElevenLabs, etc.) | Best quality/effort, SSML, many languages, streaming, no GPU ops | Per-character cost, vendor lock-in, voice cloning terms vary | **MVP default** |
| **Indic-specialised providers/models** (e.g., Sarvam, AI4Bharat Indic Parler-TTS) | Better Tamil/Hindi/etc. prosody and code-mixing | Fewer voices, verify licence/commercial terms | Best for Indian-language stations |
| **Open-source self-hosted** (Kokoro, XTTS-class, Piper, F5/Orpheus-class models) | No per-char cost, full control, private | Needs GPU + tuning, licences differ (some non-commercial!), quality varies by language | Scale / cost control phase |
| **Voice cloning** | Unique brand voice | **Needs signed consent from the voice owner**, legal + reputational risk | Only with contract |

> **Action:** run a **bake-off** — same 20 scripts x 3–4 engines, blind-rated by 10+ listeners on naturalness, warmth, pronunciation of names/loan-words, and stamina (does it sound robotic after 5 minutes?). Verify commercial-use licences and current pricing before deciding; this market changes quickly.

### 6.2 Making It Sound Like a Human RJ

- **SSML** (or the engine's style tags): `<break time="300ms"/>`, `<emphasis>`, `<prosody rate="105%" pitch="+2st">`, style/emotion tags where supported.
- **Script writing for the ear:** short clauses, fillers used sparingly ("hey", "alright"), numbers spelled out, abbreviations expanded, transliteration for names.
- **Pronunciation lexicon:** maintain a per-language dictionary (artist names, film titles, place names) -> SSML `<phoneme>` or `<sub>`.
- **Prosody variety:** the LLM returns `emotion` and `pace`; map to voice style presets. Never use one flat setting.
- **Micro-variation:** randomise pause lengths ±15% and rate ±3% to avoid a mechanical cadence.
- **Post-processing chain (ffmpeg):** high-pass 80 Hz -> gentle EQ (presence +2 dB @ 3–5 kHz) -> compressor (3:1) -> de-esser -> limiter -> loudness normalise to **-16 LUFS** (stereo streaming standard) to match music.

### 6.3 TTS Service Wrapper (interface)

```python
# tts/base.py
from abc import ABC, abstractmethod

class TTSEngine(ABC):
    @abstractmethod
    async def synthesize(self, ssml: str, voice: str, sample_rate: int = 44100) -> bytes:
        """Return PCM/WAV bytes."""

    @abstractmethod
    async def stream(self, text: str, voice: str):
        """Async generator yielding audio chunks (for live path)."""
```

Implement `AzureTTS`, `ElevenLabsTTS`, `LocalKokoroTTS` etc. behind this interface and choose via config, so vendors can be swapped or **failed over** (primary -> secondary engine on timeout/5xx).

---

## 7. Broadcast Engine — Mixing, Playout, Streaming

### 7.1 Talk-Over Mixing (the "RJ voice over intro" effect)

Do this **offline per segment** with ffmpeg so playout stays simple. We know each track's `intro_ms` (time until vocals begin). The RJ line must fit inside that window (or continue as the vocal begins with the music ducked lower).

```bash
# voice.wav  = RJ line (already loudness-normalised)
# song.wav   = full next track; we mix voice over its first N seconds
ffmpeg -y -i song.wav -i voice.wav -filter_complex "
  [1:a]asplit=2[sc][vo];
  [0:a][sc]sidechaincompress=threshold=0.03:ratio=10:attack=15:release=500[bg];
  [bg][vo]amix=inputs=2:duration=longest:normalize=0,
  alimiter=limit=0.95[out]" \
  -map "[out]" -ar 44100 -ac 2 song_with_rj.wav
```

- **Sidechain compression** ducks the music automatically whenever the voice is present, then recovers.
- `voice` should start ~0.5 s after the song starts (`adelay=500|500`) so it feels natural.
- If the RJ line is longer than `intro_ms`, either shorten the script (`max_words` computed from `intro_ms`) or start the line during the previous song's outro.

**Words-per-window budget:** at ~2.6 words/sec conversational pace, `max_words = floor((intro_ms/1000 - 0.8) * 2.6)`.

### 7.2 Liquidsoap Playout (core script)

```liquidsoap
# AI-RJ playout engine (Liquidsoap 2.2.x)
# The orchestrator pushes finished audio files into the "radio" queue over telnet.
# If the queue runs dry, the "safe" playlist plays, so there is never dead air.

settings.log.level.set(3)
# Only for local tests as root; the official Docker image already runs as a non-root user.
settings.init.allow_root.set(environment.get(default="false", "LIQ_ALLOW_ROOT") == "true")
settings.server.telnet.set(true)
settings.server.telnet.bind_addr.set("0.0.0.0")
settings.server.telnet.port.set(1234)

def env_or(name, default) =
  environment.get(default=default, name)
end

ic_host = env_or("ICECAST_HOST", "127.0.0.1")
ic_port = int_of_string(env_or("ICECAST_PORT", "8000"))
ic_pass = env_or("ICECAST_SOURCE_PASSWORD", "hackme")
safe_dir = env_or("SAFE_DIR", "/data/safe")

# 1) Main queue, filled by the orchestrator
radio = request.queue(id="radio")

# 2) Fallback playlist (never leave the stream silent)
safe = mksafe(playlist(id="safe", mode="randomize", reload_mode="watch", safe_dir))

# 3) Prefer the queue, but only switch at track boundaries (never cut a song)
station = fallback(id="station", track_sensitive=true, [radio, safe])

# 4) Log what goes to air
station.on_metadata(fun (m) -> log("ON AIR: #{m['rj_kind']} | #{m['artist']} - #{m['title']}"))

# 5) Output to Icecast (MP3 128 kbps)
output.icecast(
  %mp3(bitrate=128, samplerate=44100, stereo=true),
  host=ic_host, port=ic_port, password=ic_pass,
  mount="live.mp3", name="AI-RJ Radio", description="AI-hosted radio (PoC)",
  genre="Various", public=false,
  station
)
```

> This script was run against **Liquidsoap 2.2.4 + Icecast 2.4.4** (see the `ai_rj_station` package). Older 2.x snippets using `settings.x := ...` or `getenv(...)` do not work on 2.2. Optional hardening not included above (add and test on your version): a final `normalize`/limiter stage, a silence-detector with an emergency jingle, and a second HE-AAC output.

Pushing a segment from Python:

```python
import asyncio

async def push_to_liquidsoap(path: str, host="liquidsoap", port=1234):
    reader, writer = await asyncio.open_connection(host, port)
    writer.write(f"radio.push {path}\n".encode())
    await writer.drain()
    resp = await reader.readline()
    writer.write(b"quit\n"); await writer.drain(); writer.close()
    return resp.decode().strip()
```

Send **metadata** (now playing) using annotate URIs: `annotate:title="...",artist="...",rj_kind="music":/path/file.wav` (avoid the key `kind`: Liquidsoap uses it internally). A metadata hook in Liquidsoap posts to your API/WebSocket so the player UI updates in sync.

### 7.3 Streaming and Delivery

| Concern | Decision |
|---|---|
| Codecs | MP3 128 kbps (max compatibility), HE-AAC 48–64 kbps (mobile/data-saver) |
| Protocols | Icecast HTTP (simple, low latency ~5–10 s) + **HLS** for iOS/Android background play & CDN scaling |
| Scaling | Icecast handles hundreds of listeners per node; for thousands, put **CDN/relay** in front (each listener costs ~128 kbps = ~57 MB/h) |
| Bandwidth math | 1,000 concurrent x 128 kbps = 128 Mbps (~57 GB/h) |
| Now-playing | WebSocket/SSE pushed from the API; also ICY metadata in the stream |
| Compliance | Icecast/HLS requires music-streaming licences (see Section 12) |

---

## 8. Orchestrator — The Core Loop

### 8.1 Responsibilities

1. Keep a **look-ahead buffer** ≥ 10 min of finished audio in the Liquidsoap queue.
2. Decide the next N items using the clock + music rules.
3. Build context -> script -> moderate -> TTS -> post-process -> mix -> upload -> push.
4. Log everything (`play_log`, `segments`), expose metrics, handle failures with fallbacks.

### 8.2 Pseudocode

```python
# orchestrator/main.py
TARGET_BUFFER_SEC = 12 * 60

async def programming_loop():
    while True:
        buffered = await playout.buffered_seconds()      # sum of queued item durations
        if buffered >= TARGET_BUFFER_SEC:
            await asyncio.sleep(5); continue

        slot = await clock.next_slot()                   # from YAML clock + time of day
        try:
            item = await build_item(slot)                # returns a ready audio file path + metadata
        except Exception as e:
            log.exception("build failed", slot=slot)
            item = fallback_item(slot)                   # music-only or template link
        await playout.push(item)

async def build_item(slot):
    if slot.type == "music":
        track = await selector.pick(slot, constraints=await recent_plays())
        return MusicItem(track)

    if slot.type == "rj_link":
        nxt = await selector.peek_next_track()
        ctx = await context_builder.build(slot, next_track=nxt)
        for attempt in range(3):
            script = await llm.generate(persona, ctx, max_words=budget(nxt.intro_ms))
            verdict = await guardrails.check(script, ctx)
            if verdict.ok: break
        else:
            script = template_link(nxt)                  # safe fallback
        ssml = ssml_builder.build(script, lexicon)
        wav  = await tts.synthesize(ssml, voice=persona.voice)
        wav  = audio_fx.chain(wav)                       # EQ/comp/loudness
        mixed = mixer.duck_over_intro(nxt.file_path, wav, nxt.intro_ms)
        return LinkItem(mixed, meta=nxt)
```

### 8.3 Music Selection Algorithm

- **Hard constraints:** artist separation, song separation, language quota per hour, explicit flag by daypart, licence active.
- **Soft scoring:** `score = w1*energy_fit + w2*tempo_flow + w3*freshness + w4*popularity + w5*mood_fit + rand()`; pick top-K weighted-random.
- **Energy curve per daypart** (e.g., morning ramps up, night ramps down); penalise BPM jumps > 25 between adjacent songs.
- Later: embeddings (audio + metadata) with **pgvector** to find "songs that feel like this one."

### 8.4 Failure Handling Matrix

| Failure | Detection | Automatic response |
|---|---|---|
| LLM timeout / bad JSON | Exception / schema validation | Retry x2 -> template link |
| Moderation flag | Classifier score | Regenerate -> template |
| TTS engine down | 5xx/timeout | Failover to secondary engine -> pre-recorded generic links |
| Orchestrator crash | Liveness probe | Auto-restart; Liquidsoap keeps playing queue, then safe playlist |
| Queue empty | Buffer metric < 60 s alert | Liquidsoap fallback plays safe playlist |
| Silence on stream | `strip_blank` + external probe | Emergency jingle + page on-call |
| Icecast down | Health check | Restart container; CDN serves cached HLS segments |

---

## 9. Listener Interaction

### 9.1 Async Interaction (Phase 2 — recommended first)

**Requests and dedications** via web form, WhatsApp Business API, or Telegram bot:

```
Listener message -> sanitise + PII scrub -> moderation
   -> match song in catalog (fuzzy search / embeddings)
   -> enqueue "dedication" slot for next available break
   -> LLM writes personalised link (name + message quoted safely)
   -> normal TTS pipeline
```

**Voice notes:** listener records 10–20 s audio -> **ASR (Whisper)** -> transcript -> moderation -> RJ replies ("Priya from Chennai says..."), optionally airing the *original voice note* after moderation and consent.

### 9.2 Live Call-in / Real-Time Chat (Phase 3)

Needs a **streaming voice pipeline** with tight latency:

```
Caller (WebRTC / SIP)
   -> VAD (Silero) -> Streaming ASR (partial transcripts)
   -> LLM (streaming tokens) -> sentence chunker
   -> Streaming TTS (first audio in <300 ms)
   -> Live source -> Liquidsoap harbor input -> on air (with 7s delay buffer)
```

| Stage | Target latency |
|---|---|
| End-of-speech detection (VAD) | 200–400 ms |
| ASR final | 200–500 ms |
| LLM time-to-first-token | 300–700 ms |
| TTS first audio chunk | 200–400 ms |
| **Total mouth-to-ear** | **~1–2 s** (feels conversational) |

Key details:

- Use **LiveKit Agents** or **Pipecat** for the WebRTC voice-agent scaffolding (turn-taking, barge-in, VAD).
- For **phone-in**, use a SIP/telephony provider (Twilio, Exotel, Plivo) with an SIP->WebRTC bridge; audio is 8 kHz narrowband — apply bandwidth extension or just accept the "phone" sound (it's authentic).
- Put a **broadcast delay (5–10 s) and a "dump button"**, exactly like real radio, so moderators can cut a caller.
- Caller audio is untrusted: moderate transcript **before** the RJ answers; RJ answers are also moderated per sentence in the streaming path.
- Always get **spoken consent** ("This call may be aired on-air, OK?") and record it.

---

## 10. Frontend and Admin

### 10.1 Listener Web/Mobile Player

- Play/pause, volume, now-playing (title, artist, art), RJ "speaking" indicator, last 10 tracks, request form, share button.
- **Web:** `<audio>` for Icecast MP3; **hls.js** for HLS; Media Session API for lock-screen controls.
- **Mobile:** ExoPlayer (Android) / AVPlayer (iOS) with foreground service for background audio.
- Real-time updates via WebSocket (`/ws/nowplaying`).

### 10.2 Admin Console (React)

| Screen | Function |
|---|---|
| Live monitor | Now playing, buffer level, next 30 min timeline with scripts |
| Script review | Approve / edit / reject segments; regenerate with feedback |
| Library | Upload tracks, auto-analysis status, edit facts, licence expiry |
| Clock editor | Drag-and-drop hour clocks, daypart mapping |
| Persona editor | Edit persona bible, voice, catchphrases; A/B test versions |
| Requests | Moderation queue for listener submissions |
| Controls | Safe mode, skip, inject announcement, mute RJ, emergency jingle |
| Analytics | Listeners, average listening time, skip/drop-off, top requests |

---

## 11. Infrastructure and Deployment

### 11.1 MVP Deployment (single VM)

```yaml
# docker-compose.yml (abridged)
services:
  postgres:   { image: postgres:16, volumes: ["pgdata:/var/lib/postgresql/data"] }
  redis:      { image: redis:7 }
  icecast:    { image: moul/icecast, ports: ["8000:8000"] }
  liquidsoap: { image: savonet/liquidsoap:v2.3.0, volumes: ["./station.liq:/station.liq", "media:/data"],
                command: ["/station.liq"] }
  orchestrator: { build: ./orchestrator, depends_on: [postgres, redis, liquidsoap],
                  volumes: ["media:/data"], env_file: .env }
  api:        { build: ./api, ports: ["8080:8080"] }
  web:        { build: ./web, ports: ["80:80"] }
  prometheus: { image: prom/prometheus }
  grafana:    { image: grafana/grafana }
volumes: { pgdata: {}, media: {} }
```

- **VM size (cloud-TTS design):** 4 vCPU / 8 GB RAM / 100+ GB SSD is enough (no GPU needed).
- **Self-hosted TTS/ASR:** add 1 x GPU (24 GB class) node; keep it behind a queue with autoscaling later.

### 11.2 Production Hardening

- Orchestrator and Liquidsoap in **separate containers/hosts**; shared storage on NFS/S3-mounted cache.
- **Active/standby** playout: standby Liquidsoap mirrors the queue; float IP or DNS failover in < 30 s.
- Object storage (S3/MinIO) for the music library and rendered segments; local SSD cache.
- Secrets in a vault (no keys in `.env` in prod); rotate Icecast passwords.
- Rate-limit and WAF the listener-facing endpoints; CAPTCHA on request forms.
- Backups: daily Postgres dump + WAL archiving; media library is versioned.

### 11.3 Monitoring and Alerts (Prometheus)

| Metric | Alert threshold |
|---|---|
| `queue_buffer_seconds` | < 180 s warn, < 60 s critical |
| `silence_seconds_on_stream` | > 5 s critical |
| `tts_latency_p95`, `llm_latency_p95` | > 10 s warn |
| `tts_error_rate`, `llm_error_rate` | > 5% over 5 min |
| `moderation_reject_rate` | Sudden spike (prompt/persona regression) |
| `listeners_current`, `stream_bitrate_out` | Capacity planning |
| Loudness drift (LUFS momentary) | Outside -20 to -12 LUFS |

An **external probe** (a separate machine that connects like a listener and runs `ffmpeg silencedetect`) is essential; internal metrics can say "healthy" while the public stream is dead.

---

## 12. Legal, Licensing, and Ethics (do not skip)

| Topic | What to do |
|---|---|
| **Music licensing** | Internet radio needs public-performance/streaming licences (in India: IPRS/PPL and label agreements; other regions have equivalents, e.g., SoundExchange/ASCAP/BMI/PRS). Alternatively use royalty-free / commercially-licensed catalogs. **Confirm with a media-law professional** — this is the biggest business risk |
| **AI disclosure** | State clearly that the host is AI-generated (station page + periodic on-air line). Some jurisdictions are introducing mandatory labelling |
| **Voice rights** | Never clone or imitate a real person's voice without written, scoped consent and a contract; keep proof |
| **Content accountability** | Keep audit logs: context + script + moderation verdict for every aired segment (`segments.context_json`) |
| **News** | Use licensed feeds or link-summarise with attribution; avoid reproducing article text |
| **Privacy** | Listener names, voice notes, phone numbers = personal data. Get consent, minimise retention (e.g., delete audio after 30 days), comply with GDPR / India DPDP Act as applicable |
| **Safety** | No medical/legal/financial advice, no emergency-info claims; provide a human escalation for sensitive listener messages (e.g., self-harm mentions -> do not air, flag to moderator) |
| **Ads** | If you add sponsorship reads, mark them clearly as sponsored (advertising standards) |

---

## 13. Testing Strategy

| Level | What | How |
|---|---|---|
| Unit | Selector constraints, SSML builder, word-budget calc, guardrails | pytest, property-based tests for separation rules |
| Prompt regression | Persona consistency, no-hallucination | Golden set of 200 contexts -> LLM -> automated checks (facts subset of context, length, banned words) + LLM-as-judge for tone |
| Audio QA | Loudness, clipping, silence, ducking correctness | `ffmpeg ebur128`, `silencedetect`, spectrogram diffs |
| Integration | Full pipeline generates 1 hour of air-ready content | Run headless, assert buffer never < 60 s |
| Chaos | Kill LLM/TTS/orchestrator/Icecast mid-broadcast | Confirm fallbacks and recovery time |
| Soak | 72-hour continuous run | Watch memory leaks, drift, disk fill |
| Load | 1k–5k simulated listeners | k6/`vegeta` on stream + HLS endpoints |
| Human listening | Weekly panel of 10 listeners | Rate naturalness, repetitiveness, annoyance; track over time |
| Red-team | Prompt injection via requests, offensive dedications, PII bait | Maintain an adversarial test suite |

---

## 14. Cost Estimate (order of magnitude — verify current pricing)

Assumptions: 24×7, RJ talks ~15–20% of airtime (~4–5 h/day), ~260k characters/day of speech (~7–8M chars/month).

| Item | Estimate / month | Notes |
|---|---|---|
| Cloud TTS (standard neural) | ~USD 100–150 | Premium expressive voices can be **5–10x higher** |
| LLM script generation | ~USD 10–60 | ~2–3k segments/day x ~300 tokens; depends on model tier |
| ASR (if voice notes/call-in) | ~USD 20–200 | Usage-driven |
| Compute (VM/K8s, no GPU) | ~USD 60–200 | Single 4 vCPU node -> small cluster |
| GPU (only if self-hosting TTS/ASR/LLM) | ~USD 300–1,200 | 1 x 24 GB GPU, on-demand vs reserved |
| Bandwidth / CDN | ~USD 0.02–0.08 per GB | 1,000 avg listeners ≈ 40 TB/month at 128 kbps -> **major cost driver at scale**; use HE-AAC 64 kbps to halve |
| Music licensing | Varies widely | Often the **largest** cost; negotiate early |
| Monitoring/Sentry, misc | ~USD 30–100 | |

**Cost levers:** cache reusable segments (station IDs, time-of-day greetings) · cheaper TTS voice for news, expressive voice for personality links · lower bitrate for mobile · generate segments in batches during off-peak.

---

## 15. Roadmap and Milestones

| Phase | Duration | Deliverables | Exit criteria |
|---|---|---|---|
| **0. Discovery** | 1 week | Persona bible, language decision, TTS/LLM bake-off, licensing route | Chosen engines; 10-min demo clip approved |
| **1. MVP station** | 3–4 weeks | Library ingest + analysis, selector, clock, LLM link generation, TTS, ffmpeg mixer, Liquidsoap + Icecast, minimal web player, safe-mode fallback | 24-hour unattended run, zero dead air |
| **2. Quality + safety** | 3 weeks | Guardrails, fact-check, moderation, admin console, weather/news segments, monitoring/alerts, external probe | 72-hour soak test; moderation red-team passed |
| **3. Interaction** | 3–4 weeks | Requests/dedications (web + WhatsApp), voice notes with ASR, listener analytics | Dedications on-air daily; <1% rejected-after-air |
| **4. Live/real-time** | 4–6 weeks | WebRTC/SIP call-in, streaming pipeline, broadcast delay + dump button | End-to-end latency < 2 s; moderator tools in place |
| **5. Scale + growth** | Ongoing | HLS + CDN, mobile apps, multi-persona/multi-station, personalisation, sponsorship tools, HA playout | 5k concurrent listeners load-tested |

**Team (MVP):** 1 backend/ML-ops engineer (Python), 1 audio/streaming engineer (Liquidsoap/ffmpeg) — can be the same person early, 1 frontend engineer, 0.5 designer, 0.5 content/persona writer, part-time legal advisor. Realistic **MVP in ~6–8 weeks** with 2–3 engineers.

---

## 16. Risks and Mitigations

| Risk | Impact | Mitigation |
|---|---|---|
| Music licensing not secured | Takedown / legal | Start licensing in Phase 0; fall back to royalty-free catalog |
| Robotic/repetitive RJ | Listener churn | Bake-off, prosody variation, anti-repetition, weekly listening panel |
| Hallucinated facts | Credibility loss | Grounded context only, `used_facts` verification, template fallback |
| Offensive output / prompt injection | Reputation, legal | Untrusted-input handling, moderation both sides, delay + dump button |
| Vendor outage / price change | Downtime, cost | Engine abstraction + secondary provider, cached segments |
| Dead air | Immediate audience loss | Look-ahead buffer, safe playlist, silence probe, HA playout |
| Voice/persona rights disputes | Legal | Original synthetic voice or documented consent |
| Cost blow-out (bandwidth/TTS) | Margin | CDN, lower bitrate, caching, usage dashboards |
| Indic-language quality gaps | Poor UX | Language-specific bake-off, pronunciation lexicon, human review of first weeks |

---

## 17. Suggested Repository Layout

```
ai-rj/
├── docker-compose.yml
├── liquidsoap/
│   └── station.liq
├── orchestrator/
│   ├── main.py                 # programming loop
│   ├── clock/                  # YAML clocks + loader
│   ├── selector/               # music selection rules + scoring
│   ├── context/                # weather, news, trivia, requests builders
│   ├── llm/                    # provider adapters, prompts, schemas
│   ├── guardrails/             # moderation, fact-check, blocklists
│   ├── tts/                    # engine adapters (base.py, azure.py, ...)
│   ├── audio/                  # fx chain, ducking mixer, loudness
│   ├── playout/                # liquidsoap client, buffer tracking
│   └── models/                 # SQLAlchemy models, migrations (Alembic)
├── api/                        # FastAPI: now-playing, requests, admin
├── web/                        # React listener player + admin console
├── mobile/                     # Flutter/Kotlin app
├── realtime/                   # LiveKit/Pipecat voice agent (Phase 4)
├── ops/                        # Prometheus rules, Grafana dashboards, probes
└── docs/                       # persona bible, runbooks, licences
```

---

## 18. Immediate Next Steps (First 7 Days)

1. Decide **language(s), station name, target audience** and write the persona bible.
2. Decide the **music source** (licensed catalog vs royalty-free) and start the licensing conversation.
3. Run the **TTS bake-off** (3–4 engines x 20 scripts) and pick primary + fallback.
4. Stand up **Icecast + Liquidsoap** with a 20-song safe playlist streaming to a test page.
5. Build the **thin vertical slice:** one hard-coded "song intro" -> LLM -> TTS -> ffmpeg duck-mix -> push to queue -> hear it on the stream.
6. Define success metrics: dead-air minutes/week (target 0), average listening time, listener-rated naturalness (≥ 4/5), moderation-fail-after-air (0).

---

### Appendix A — Glossary

- **RJ** — Radio Jockey (radio host). **Dead air** — unintended silence on the broadcast.
- **Talk-over / ramp** — voice speaking over a song's instrumental intro.
- **Ducking** — automatically lowering music volume while the voice speaks.
- **Clock** — hour template defining the order of segments.
- **LUFS** — loudness unit used for normalisation; -16 LUFS is a common streaming target.
- **Harbor** — Liquidsoap input that accepts live connections.
- **SSML** — Speech Synthesis Markup Language for controlling TTS prosody.
- **HLS** — HTTP Live Streaming; segment-based delivery friendly to CDNs and mobile OSes.

### Appendix B — Sample Persona Prompt Snippet (Tanglish example)

```text
You are RJ Nila, a cheerful, witty AI radio host. You speak in natural Tamil-English mix,
short spoken sentences, like a friendly older sister. You love old melodies but keep the
energy fresh. Mention the song and artist naturally. Never claim to be human.
If asked about something not in CONTEXT, say you'll check and move on.
```

*Note: model, voice-engine and pricing recommendations reflect general market knowledge and change frequently — validate with a short proof-of-concept before committing.*
