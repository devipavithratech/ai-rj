# Live latency, real vendors

Generated 2026-10-08T10:28:18 on `DeviPavithra-R` (Python 3.10.8).

## TTS time-to-first-audio (ENG-083)

Budget: p95 < 400 ms. Each row = sentences x repeats real requests.

| variant | lang | voice | n | first audio p50 ms | p95 ms | full utterance p50 ms | within budget |
|---|---|---|---:|---:|---:|---:|---|
| edge-cold | en | en-IN-NeerjaNeural | 5 | 2174.6 | 3676.5 | 2892.3 | NO |
| edge-cold | ta | ta-IN-PallaviNeural | 5 | 2178.1 | 8285.4 | 3315.6 | NO |
| edge-keepalive | en | en-IN-NeerjaNeural | 5 | 658.1 | 838.3 | 1514.9 | NO |
| edge-keepalive | ta | ta-IN-PallaviNeural | 5 | 665.0 | 1360.9 | 1234.0 | NO |
| synth-then-chunk | en | en-IN-NeerjaNeural | 5 | 3063.2 | 14268.2 | 3067.4 | NO |
| synth-then-chunk | ta | ta-IN-PallaviNeural | 5 | 1979.3 | 11200.4 | 1984.3 | NO |
