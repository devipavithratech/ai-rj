# Live latency, real vendors

Generated 2026-10-08T10:39:11 on `DeviPavithra-R` (Python 3.10.8).

## TTS time-to-first-audio (ENG-083)

Budget: p95 < 400 ms. Each row = sentences x repeats real requests.

| variant | lang | voice | n | first audio p50 ms | p95 ms | full utterance p50 ms | within budget |
|---|---|---|---:|---:|---:|---:|---|
| edge-cold | en | en-IN-NeerjaNeural | 15 | 864.3 | 1044.1 | 1219.6 | NO |
| edge-cold | ta | ta-IN-PallaviNeural | 15 | 903.8 | 1021.1 | 1248.4 | NO |
| edge-keepalive | en | en-IN-NeerjaNeural | 15 | 193.3 | 211.3 | 318.4 | yes |
| edge-keepalive | ta | ta-IN-PallaviNeural | 15 | 231.5 | 276.7 | 384.0 | yes |
| synth-then-chunk | en | en-IN-NeerjaNeural | 15 | 1420.7 | 2276.1 | 1426.4 | NO |
| synth-then-chunk | ta | ta-IN-PallaviNeural | 15 | 1583.8 | 2111.5 | 1587.1 | NO |

## Call session end to end (ENG-082 / ENG-089)

Vendors that actually ran:

- asr: `SIMULATED (250 ms fixed delay, no ASR vendor)`
- llm: `ollama-stream:llama3.2:1b`
- tts: `stream:edge-native+keepalive`
- llm_model: `llama3.2:1b`

```
stage              n    p50 ms    p95 ms   budget  ok
asr               10     256.8     262.2      500  yes
llm_ttft          10     964.1    5606.0      700  NO
chunker           10     168.5     175.4      300  yes
tts_first_audio   10     225.1     461.4      400  NO
playout           10       0.0       0.0      100  yes
voice_to_voice    10    2033.8    6681.8     1500  NO
voice-to-voice p95 within budget: FAIL (incl. 300 ms VAD hangover)
```

Sample replies:

> RJ Nila here, the station's AI host.
> We have some great holiday playlists available on our app and website if you'd like to explore those instead of playing specific songs.
> How can I help with that while you're calling in?
> RJ Nila here, the station's AI host.
> We've had some wonderful listeners like you share their favorite songs or memories to brighten up our evenings.
> Have a great rest of your evening, Ravi!
