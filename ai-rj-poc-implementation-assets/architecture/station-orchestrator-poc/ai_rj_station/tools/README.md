# tools/ — evaluation and test harnesses

Command-line tools that produce the **evidence** for the Phase 0 decisions and the phase exits.
Run them from `<POC>` (`python tools/<name>.py ...`); they add `orchestrator/` to `sys.path` themselves.
Tests: `cd tests && python -m unittest test_tools -v` (fast; no network, no API keys).

| Tool | Task | What it does | Needs |
|---|---|---|---|
| `tts_bakeoff.py` | ENG-013 | Same scripts × voices from a YAML config → clips with random ids, blind listening sheet, answer key, duration/WPM/RTF metrics; `--score` aggregates filled sheets per voice | `tts` package (Agent C) or edge-tts/espeak via rj_poc; ffmpeg |
| `llm_eval.py` | ENG-014 | N contexts through each LLM adapter → first-attempt guardrail pass rate, error rate, latency p50/p95, word-budget adherence, blind A/B sheet + key; `--score-ab` | `ANTHROPIC_API_KEY` for `anthropic`, `OLLAMA_URL` for `ollama:` |
| `make_demo_clip.py` | ENG-016 | Renders a ~10-min clip with the real per-slot renderers (links, breaks, songs) over the demo library + a cue sheet with every RJ line | ffmpeg + a working TTS (exits 2 with a clear message otherwise) |
| `soak.py` | ENG-049, ENG-133, ENG-135 | `--simulate H`: real Station + Playout vs a simulated-clock fake Liquidsoap (72 h in ~1 min), asserts zero underruns, bounded memory/DB. `--render --hours H`: the **full rendering pipeline** (`create_station`: YAML clocks, writer, TTS router, mixing, guardrails) against the same telnet stand-in with real file durations; air time advances by render wall time, jumps when idle; report = items, underruns, min buffer, QA failures, air time (JSON + .md). `--stream URL --hours H`: external silence monitor → JSONL | ffmpeg; `--render`: a TTS (edge-tts needs internet), Ollama for `--llm ollama` |
| `tone_score.py` | ENG-131 | Tone / persona-consistency scorer used by `tests/test_prompt_regression.py`: persona banned phrases, human claims, catchphrase overuse, sentence length, energy vs daypart, language mix; `--history f.jsonl` prints the trend | PyYAML |
| `distribution.py` | ENG-095 | Directory kit from `content/station.yaml`: `.pls/.m3u/.xspf`, radio-browser payload (+ guarded `--submit-radio-browser --yes`), TuneIn/Radio Garden/Alexa checklist, `icecast.env`, readiness report, `--probe` (ffprobe the streams). See `docs/distribution.md` | ffprobe for `--probe` |
| `load_test.py` | ENG-106, ENG-136 | asyncio HTTP listener simulator: N connections with ramp-up; connect time, TTFB, bytes/s, drops, starved listeners | nothing beyond Python |
| `listening_panel.py` | ENG-137 | Aggregates weekly panel CSVs (template in `templates/`) per segment type / voice / language; markdown report with trend and targets | nothing |

## Examples

```bash
# ENG-013: bake-off (edit the voices to your shortlist), then score the raters' sheets
python tools/tts_bakeoff.py tools/templates/tts_bakeoff.example.yaml --out bakeoff/2026-10
python tools/tts_bakeoff.py --score bakeoff/2026-10/rater_*.csv --key bakeoff/2026-10/answer_key.csv

# ENG-014: LLM evaluation (template baseline vs Claude vs a local model)
python tools/llm_eval.py -n 50 --adapters template,anthropic,ollama:llama3.1 --out eval/2026-10
python tools/llm_eval.py -n 30 --language "Tamil-English (Tanglish)" --adapters anthropic --out eval/ta

# ENG-016: 10-minute demo clip (template LLM + edge-tts by default)
python tools/make_demo_clip.py --minutes 10 --out demo/demo_10min.mp3
python tools/make_demo_clip.py --llm anthropic --voice ta-IN-PallaviNeural --language Tamil --out demo/ta.mp3

# ENG-049 / ENG-135: soak
python tools/soak.py --simulate 72 --report soak_sim_72h.json
python tools/soak.py --stream http://radio.example:8000/live.mp3 --hours 24 --report soak_live.jsonl

# ENG-133: 1 hour of air-ready content through the real pipeline (template writer + edge-tts)
python tools/soak.py --render --hours 1 --llm template --tts edge --report docs/reports/render_soak_1h_template_edge.json
OLLAMA_MODEL=llama3 python tools/soak.py --render --hours 1 --llm ollama --tts edge --report docs/reports/render_soak_1h_ollama_edge.json

# ENG-131: tone trend over regression runs (RJ_TONE_HISTORY=... python -m pytest tests/test_prompt_regression.py)
python tools/tone_score.py --history docs/reports/tone_history.jsonl
python tools/tone_score.py --text "Pull up a chair, night owls." --persona rj_arjun --daypart night

# ENG-095: directory kit
python tools/distribution.py --public-url https://radio.example.in --out dist/ --probe

# ENG-106 / ENG-136: load (run from several machines for thousands of listeners)
python tools/load_test.py http://radio.example:8000/live.mp3 -n 1000 --ramp 120 --duration 600 --kbps 128 --json load.json

# ENG-137: weekly listening panel
python tools/listening_panel.py --template > panel/2026-W41.csv
python tools/listening_panel.py panel/*.csv --out reports/listening_panel.md
```

## What these tools do and do not prove

- `soak.py --render` proves the **rendering pipeline** keeps the buffer full in real render time
  (writer + TTS + ffmpeg + QA). Liquidsoap/Icecast are still the telnet stand-in; first prefill is
  done before "air" starts (clock frozen), like starting the station ahead of time.
- `soak.py --simulate` proves the **orchestrator logic** (buffer accounting, fallbacks, bounded memory
  and DB growth) over long periods. It does **not** exercise LLM/TTS/ffmpeg/Liquidsoap/Icecast — use
  `--stream` against the real deployment for that, and watch host metrics (memory, disk) alongside.
- `load_test.py` measures what one client box sees. For 5 000 listeners use several hosts and test the
  CDN/edge you will actually run; HLS needs a playlist-aware client (k6 / vegeta).
- `tts_bakeoff.py` / `llm_eval.py` produce sheets; the decision needs real human ratings
  (≥ 10 raters, native Tamil speakers for Tamil/Tanglish) recorded in
  `docs/decisions/ADR-0003-tts-llm-selection.md`.
- The demo clip uses the synthetic demo library (no copyrighted music) and the template LLM by default;
  the Phase 0 exit needs it rendered with the **chosen** engines and approved by stakeholders.
