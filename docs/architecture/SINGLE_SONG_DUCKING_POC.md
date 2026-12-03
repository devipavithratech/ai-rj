# AI-RJ Proof of Concept — Song intro → LLM → TTS → mixed audio

One command builds an "air-ready" radio item: the RJ speaks over the instrumental intro of the next song, with the music automatically ducked under the voice.

```
track + facts ──► grounded context ──► LLM (JSON) ──► guardrails ──► TTS ──► fit to intro window
                                                                               │
 air-ready MP3  ◄── loudness/limiter ◄── sidechain-duck mix ◄── voice FX ◄─────┘
```

## Quick start

```bash
# system deps (Ubuntu/Debian)
sudo apt install ffmpeg espeak-ng
pip install -r requirements.txt

python rj_poc.py selftest        # 20 tests, no network / API key needed
python rj_poc.py demo --plot     # synthetic song, template LLM, edge-tts (falls back to espeak-ng)
```

Outputs land in `./out`: `neon_monsoon_with_rj.mp3`, `.wav`, `report.json`, `ducking.png`.

### Use the real LLM and a neural voice
```bash
export ANTHROPIC_API_KEY=your_anthropic_api_key_heresk-ant-...           # optional: RJ_LLM_MODEL=<model id> to override (default claude-sonnet-5)
python rj_poc.py demo --llm anthropic --tts edge --voice en-IN-NeerjaNeural --plot \
    --time 07:42 --weather "29 C, partly cloudy" --dedication Priya "Happy birthday Anna!"
```
Other voices: `ta-IN-PallaviNeural` (Tamil), `hi-IN-SwaraNeural` (Hindi). Add `--language "Tamil-English mix"` to change how the RJ speaks.

### Use your own song
```bash
python rj_poc.py run --track mysong.mp3 --meta mysong.json --plot
```
```json
{"title": "Song Name", "artist": "Artist", "language": "en", "mood": "upbeat",
 "intro_ms": 12000,
 "facts": ["Only facts you have verified go here; the RJ may not say anything else."]}
```
`intro_ms` = time until vocals start. In production this is auto-detected at library ingest.

### Push to a running Liquidsoap station
Requires `settings.server.telnet := true` and a `request.queue(id="radio")` (see the implementation plan, section 7.2):
```bash
python rj_poc.py demo --push localhost:1234
```

## What each step does (and where to grow it)

| Step | In this PoC | Production upgrade |
|---|---|---|
| Context | track facts, daypart, weather string, sanitised dedication | weather/news APIs, DB-backed facts, recent-lines memory |
| Word budget | `(intro_s − 0.9) × 2.6 words/s` | per-language speaking-rate calibration |
| LLM | Anthropic provider + offline template provider | provider fallback chain, prompt versioning, cache |
| Guardrails | length, banned words, markup, title present, **no invented numbers**, `used_facts ⊆ context`, retry with rejection reasons, template fallback | moderation model, NER-based fact check, human review queue |
| TTS | edge-tts neural voice, espeak-ng offline fallback | SSML/lexicon, secondary paid/self-hosted engine, streaming |
| Fit to window | speed up ≤12% → ask LLM for shorter line (×2) → tempo ≤1.25 + trim | measure words/sec per voice to pre-empt overruns |
| Voice FX | HPF, +2 dB presence EQ, compressor, loudness to −15 LUFS | de-esser, per-voice presets |
| Mix | ffmpeg sidechain compression, voice delayed 0.5 s, limiter, final −16 LUFS | run inside the orchestrator worker; Liquidsoap plays result |
| Verification | duck depth, music recovery, voice-ends-before-vocals, LUFS | fail the item and re-render if any check fails |

## Tuning knobs (top of `rj_poc.py`)
`LEAD_IN_S`, `WORDS_PER_SEC`, `MUSIC_LUFS`, `VOICE_LUFS`, `FINAL_LUFS`, `DUCK_THRESHOLD`, `DUCK_RATIO`, `DUCK_ATTACK_MS`, `DUCK_RELEASE_MS`.
Lower `DUCK_THRESHOLD` or raise `DUCK_RATIO` to duck the music harder (default ≈ 10 dB).

## Known limits of this PoC
- The demo song is synthetic (so no copyrighted audio ships with the PoC). Real songs need `intro_ms` from analysis.
- Talk-over is only applied to the song's intro. Back-announcements over outros, jingles, crossfades and the queue buffer belong to the orchestrator + Liquidsoap (see the plan).
- No SSML/pronunciation lexicon yet; edge-tts is called with plain text.
- Moderation here is rule-based; add a moderation model before airing listener content.
