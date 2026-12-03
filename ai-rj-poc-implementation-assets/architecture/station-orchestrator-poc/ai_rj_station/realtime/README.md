# realtime/ — live call-in pipeline (Phase 4, ENG-080 – ENG-089)

**Status: PoC scaffolding.** The core logic (chunker, live moderation, consent, delay line, latency
measurement, call session orchestration) works and is unit-tested with fakes
(`tests/test_realtime.py`). **Run against real vendors here:** edge-tts native streaming (EN + TA) and
Ollama streaming (`llama3.2:1b`) through `CallSession` — see "Measured" below. The other vendor adapters
(faster-whisper, Deepgram, Anthropic streaming, LiveKit worker, SIP) are written but **have not been
run here**: no LiveKit server, no telephony trunk, no ASR/Anthropic keys. Treat them as starting points.

```
caller (WebRTC / SIP)
  -> VAD + streaming ASR (asr.py: EnergyVAD, FasterWhisperASR, DeepgramASR)
  -> [consent gate] (consent.py: ConsentFlow)                       ENG-088
  -> live moderation of the caller turn (moderation.py)              ENG-087
  -> streaming LLM (llm_stream.py: AnthropicStreamingLLM)            ENG-082
  -> sentence chunker (chunker.py: SentenceChunker)                  ENG-082
  -> live moderation of each RJ sentence (moderation.py)             ENG-087
  -> streaming TTS (tts_stream.py: EdgeStreamingTTS -> FallbackStreamingTTS ->
                    EngineStreamAdapter over tts.base.TTSEngine)                      ENG-083
  -> caller sink  +  air sink = broadcast delay line (delay.py)      ENG-085
  -> Liquidsoap harbor input (ENG-084, owned by infra - not built here)
```
`session.py: CallSession` wires these together, with turn-taking, barge-in and per-stage latency
marks (`latency.py`, ENG-089).

## Modules

| File | What | Tested |
|---|---|---|
| `chunker.py` | `SentenceChunker(min_chars, max_chars, clause_chars, first_min_chars)`: `feed(tokens) -> [chunks]`, `flush()`. Handles abbreviations, initials, decimals, ellipses, `।`/`॥`. | yes |
| `moderation.py` | `LiveModerator.check_caller(text)`, `.check_rj(chunk) -> Verdict(ok, reasons, escalation)`. Uses `guardrails` (Blocklist, HeuristicModerator, escalation) if importable, else `rj_poc.BANNED`. | yes |
| `consent.py` | `ConsentFlow(subject, language, store)`: `start() -> prompt`, `on_answer(text, audio_ref) -> next line`; en/ta/hi yes/no parsing; fails closed. | yes |
| `delay.py` | `DelayLine(delay_s, fmt, filler, bleep)`: `write`, `read`, `dump`; `DelayControl(line, store).dump(actor, reason)`, `.set_delay`, `.status()`. | yes |
| `latency.py` | `LatencyTracker.mark/report`; `python -m realtime.latency` simulation; `--tts-bench` (time-to-first-audio, EN + TA, per TTS variant) and `--real` (CallSession with real LLM + TTS, ASR simulated and labelled), `--out` writes JSON + markdown. | yes |
| `session.py` | `CallSession(asr, llm, tts, sink, moderator=, latency=, consent=, air_sink=, store=)`, `await run(frames)`. | yes (fakes) |
| `tts_stream.py` | `EdgeStreamingTTS(voice, keep_alive=)`: true streaming — `edge_tts` MP3 chunks piped through `ffmpeg` (`Mp3PipeDecoder`, probing off) into 20 ms PCM frames as they arrive; `keep_alive=True` reuses one websocket per call (`EdgeWarmSocket`, `await tts.warm()` on connect). `FallbackStreamingTTS(primary, fallback)`: falls back before the first frame only. `EngineStreamAdapter(engine, profile)`: synth-then-chunk over any `TTSEngine` (the fallback). `make_streaming_tts("auto"\|"edge"\|"router")`. | yes (real ffmpeg + fake vendor); measured live |
| `asr.py` | `Transcript`, `EnergyVAD` (tested), `FasterWhisperASR`, `DeepgramASR` (untested). | partly |
| `llm_stream.py` | `AnthropicStreamingLLM` (`client.messages.stream`, model `RJ_REALTIME_MODEL`, default `claude-haiku-4-5`), `OllamaStreamingLLM` (`/api/chat` NDJSON, model `RJ_REALTIME_OLLAMA_MODEL` / `OLLAMA_MODEL`, default `llama3.2:1b`, `warm()` preloads), `TemplateStreamingLLM`; `make_streaming_llm("ollama:<model>")`. | Anthropic: fake client; Ollama: fake server + measured live |
| `livekit_agent.py` | Optional LiveKit Agents worker reusing chunker/moderation/consent. | **no** |
| `sip/` | LiveKit SIP trunk + dispatch rule templates, Asterisk bridge examples. | **no** |
| `fakes.py` | Fake ASR/LLM/TTS/sink/store for tests and the latency simulation. | — |

## Try it without any vendor

```bash
cd <POC>
python -m realtime.latency --turns 20                 # simulated stage delays -> p50/p95 table vs budget
python -m realtime.latency --ttft-ms 900 --budget-ms 1500   # see it fail the budget
```
The simulation numbers prove the **measurement**, not real vendor latency.

## Measured with real vendors (2026-10-08, Windows laptop, India, home internet)

```bash
python -m realtime.latency --tts-bench --bench-repeats 3 --real --llm ollama:llama3.2:1b        --tts edge-keepalive --turns 10 --out docs/reports/latency_real_edge_ollama
python -m realtime.latency --real --llm template --tts edge-keepalive --turns 10 --out docs/reports/latency_real_edge_template
```

TTS time to first audio (15 sentences per row, `docs/reports/latency_real_edge_ollama.md`):

| variant | EN p50 / p95 ms | TA p50 / p95 ms | < 400 ms |
|---|---|---|---|
| edge keep-alive socket (streaming) | 193 / 211 | 232 / 277 | yes |
| edge new socket per sentence (streaming) | 864 / 1044 | 904 / 1021 | no |
| synth-then-chunk (router fallback) | 1421 / 2276 | 1584 / 2112 | no |

Under concurrent load (a render soak using edge-tts at the same time) keep-alive was 658 / 838 ms (EN)
and 665 / 1361 ms (TA) (`docs/reports/latency_tts_bench_during_render_soak.md`): the edge service's
time-to-first-byte varies, and nothing in our code is on that path (decode adds ~10 ms).

Call session, 10 turns, ASR **simulated** at 250 ms, +300 ms VAD hangover:

| LLM | LLM TTFT p50 / p95 | TTS first audio p50 / p95 | voice-to-voice p50 / p95 | < 1.5 s budget |
|---|---|---|---|---|
| template (no model) | 2 / 2 ms | 285 / 545 ms | 840 / 1109 ms | pass |
| Ollama `llama3.2:1b` (CPU/GPU split, this laptop) | 964 / 5606 ms | 225 / 461 ms | 2034 / 6682 ms | fail |

So the speech path (chunker + streaming TTS + playout) fits the budget; the end-to-end AC (< 2 s)
depends on the LLM: a local 1B model on a laptop is too slow at p95. Re-run with
`--llm anthropic` (`RJ_REALTIME_MODEL=claude-haiku-4-5`, needs `ANTHROPIC_API_KEY`) or a GPU-hosted
model, and with a real streaming ASR, before signing off ENG-089 in `docs/decisions/phase_exit_checklists.md`.

## Running with LiveKit (WebRTC callers) — untested here

1. Run a LiveKit server (`livekit-server --dev`, or LiveKit Cloud).
2. `pip install "livekit-agents[silero,deepgram,anthropic,azure]~=1.0"`
3. Set `LIVEKIT_URL`, `LIVEKIT_API_KEY`, `LIVEKIT_API_SECRET`, `DEEPGRAM_API_KEY`, `ANTHROPIC_API_KEY`,
   `AZURE_SPEECH_KEY`/`AZURE_SPEECH_REGION` (or `RJ_LIVEKIT_TTS=elevenlabs` + key), optional `RJ_REALTIME_MODEL`.
4. `cd <POC> && python -m realtime.livekit_agent dev`, then join the room from the LiveKit
   Agents Playground or any LiveKit client.
5. Getting the call **on air**: subscribe to the room's mixed audio (LiveKit Egress → RTMP/Icecast,
   or a small `rtc` track subscriber) and write it into `DelayLine` → Liquidsoap harbor. That bridge
   is not built (depends on ENG-084).

Pipecat is an equally valid framework; `CallSession`'s protocols map onto Pipecat processors
in the same way (ASR → LLM → moderation filter → TTS). We picked LiveKit for the scaffold
because it ships SIP ingress.

## Phone-in via SIP (ENG-086) — config only

Not runnable here: it needs a phone number from a telephony provider (Exotel / Plivo / Twilio),
a LiveKit SIP service and public network access.

- **Direct**: provider SIP trunk → LiveKit SIP. Create `sip/livekit_inbound_trunk.json` and
  `sip/livekit_dispatch_rule.json` with `lk sip inbound create` / `lk sip dispatch create`;
  each call becomes a room `call-<n>` and the `ai-rj-caller` agent joins it.
- **Via Asterisk** (provider can only reach a fixed IP, or the station already runs a PBX):
  `sip/asterisk/pjsip.conf.example` + `extensions.conf.example` bridge provider → LiveKit.
- Telephone audio is 8 kHz narrowband; accept the "phone sound" on air or add bandwidth extension.
- Indian regulation on recording/broadcasting calls and on SIP/VoIP interconnect must be checked
  with the provider and counsel before launch (see `docs/decisions/`).

## Operational rules baked into the code

- Nothing reaches the air sink before consent is granted. With a store supplied (production), consent
  counts only once the record — including the recorded answer (`consent_dir` WAV) — is stored; a
  missing recording or a DB error means "not granted". Without a store (demos/tests) consent is in memory only.
- Unsafe caller turns are never answered on air (deflection line; sensitive ones → escalation).
- Unsafe RJ sentences are dropped before TTS (`rj_unsafe_policy="skip"`, or `"abort"` the reply).
- Every byte through `DelayLine` airs at least `delay_s` (default 7 s) after it was written;
  `DelayControl.dump()` discards everything buffered and plays a bleep, then filler while it rebuilds.
