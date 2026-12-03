# ADR-0003 — TTS and LLM selection: results record (ENG-013, ENG-014)

**Status:** DRAFT – no bake-off or evaluation has been run with human raters yet. Requires sign-off
by the tech lead and the program head once the results tables below are filled from real runs.

## How to produce the evidence

TTS (ENG-013) — 20 scripts × 3–4 engines, ≥ 10 blind raters:
```bash
python tools/tts_bakeoff.py tools/templates/tts_bakeoff.example.yaml --out bakeoff/<date>
# give bakeoff/<date>/listening_sheet.csv + clips/ to each rater; collect one filled CSV per rater
python tools/tts_bakeoff.py --score bakeoff/<date>/rater_*.csv --key bakeoff/<date>/answer_key.csv
```
LLM (ENG-014) — same contexts through each adapter, first-attempt guardrail pass rate + blind A/B:
```bash
python tools/llm_eval.py -n 50 --adapters template,anthropic:<model>,ollama:<model> --language "Tamil-English (Tanglish)" --out eval/<date>
python tools/llm_eval.py --score-ab eval/<date>/ab_sheet_filled.csv --key eval/<date>/ab_key.csv
```

## TTS results (fill in)

| Voice id | Provider | Naturalness | Warmth | Pronunciation | Stamina | Overall | Mean RTF | Licence verified (commercial broadcast use, price) |
|---|---|---|---|---|---|---|---|---|
| | | | | | | | | |

Raters: __ (target ≥ 10, including native Tamil speakers). Date: __.
Decision: primary = __, secondary = __. Custom/cloned voices: none without a signed consent contract (ENG-112).

## LLM results (fill in)

| Adapter / model | Pass rate (1st attempt) | Budget adherence | p95 latency | A/B win rate | Cost / 1k segments | Structured output mode |
|---|---|---|---|---|---|---|
| | | | | | | |

Decision per segment tier: links/breaks = __; news/long-form = __; live calls = __ (`RJ_REALTIME_MODEL`).

## Sign-off

| Role | Name | Decision | Date |
|---|---|---|---|
| Tech lead | | | |
| Program head | | | |
