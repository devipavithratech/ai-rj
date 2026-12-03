# Live latency, real vendors

Generated 2026-10-08T11:05:33 on `DeviPavithra-R` (Python 3.10.8).

## Call session end to end (ENG-082 / ENG-089)

Vendors that actually ran:

- asr: `SIMULATED (250 ms fixed delay, no ASR vendor)`
- llm: `template-stream`
- tts: `stream:edge-native+keepalive`
- llm_model: `None`

```
stage              n    p50 ms    p95 ms   budget  ok
asr               10     257.9     264.0      500  yes
llm_ttft          10       1.6       2.0      700  yes
chunker           10       0.2       0.3      300  yes
tts_first_audio   10     285.1     545.1      400  NO
playout           10       0.0       0.0      100  yes
voice_to_voice    10     840.4    1108.8     1500  yes
voice-to-voice p95 within budget: PASS (incl. 300 ms VAD hangover)
```

Sample replies:

> Thanks for calling, Priya!
> Lovely to have you on the show.
> Stay tuned, there is more music coming right up.
> Thanks for calling, Ravi!
> Lovely to have you on the show.
> Stay tuned, there is more music coming right up.
