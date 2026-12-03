# Success metrics (ENG-015)

**Status:** DRAFT – requires sign-off by the product owner (targets) and the client (reporting).
Used by ENG-150 (`metrics-validation-template.md`).

Each metric has a precise definition, a target, and the place in **this codebase** that produces the
number. "Gap" marks where the measurement does not exist yet.

| # | Metric | Definition | Target | Measured by | Gap |
|---|---|---|---|---|---|
| M1 | **Dead air** | Minutes per week in which the public stream is silent (< −50 dBFS) for ≥ 2 s continuously, or unreachable, as heard by an external listener | **0 min/week** | `tools/soak.py --stream URL --hours 168` (rolling 60 s windows, JSONL report: `silent_s`, `error`) run from a machine outside the station; `orchestrator/probe.py` in cron for alerting | Needs a permanently running external monitor host (ops) |
| M2 | **Buffer underruns (internal)** | Times the playout queue ran empty (orchestrator view) | 0 | `status.json` → `buffered_s`, LOW BUFFER log lines; `tools/soak.py --simulate` for logic | Prometheus alert on `buffered_s` (Agent E/F) |
| M3 | **Average listening time** | Mean session length of listeners on the internet stream, per day | Baseline in week 1, then +10 % by week 8 | Icecast access log (connection duration per listener), or `Store.listener_stats()` samples (concurrency only) | Session-length parser for the Icecast access log is not built; FM audience needs the client's ratings data |
| M4 | **Listener-rated naturalness** | Mean 1–5 naturalness from the weekly panel (≥ 10 listeners) | **≥ 4.0** | `tools/listening_panel.py` over the weekly CSVs | Panel must be recruited (ENG-137) |
| M5 | **Moderation-fail-after-air** | Aired segments later found to violate the safety policy, per week | **0** | Moderator review / complaints logged as escalations with `source="post_air"`; `Store.escalations()` | Post-air complaint intake form + tagging not built |
| M6 | **Rejected-after-air rate** (Phase 3) | Dedications aired then retracted / complained about ÷ dedications aired | **< 1 %** | `listener_requests` status history + escalations | Same as M5 |
| M7 | **Guardrail first-pass rate** | Share of generated scripts passing all checks on the first attempt | ≥ 90 % (template fallback covers the rest) | Segment records (`segments` table, `info`), `tools/llm_eval.py` offline | — |
| M8 | **Template-fallback rate** | Share of RJ segments that aired the safe template instead of the LLM script | ≤ 5 % | `station.template_fallbacks`, status.json | — |
| M9 | **Live-call latency** (Phase 4) | p95 voice-to-voice (caller stops → RJ audio starts) | **< 1.5 s** (hard limit 2 s) | `realtime.latency.LatencyTracker.report()` around real adapters | Real-vendor run not done |
| M10 | **Concurrent listeners sustained** (Phase 5) | Listeners connected with < 1 % drops and ≥ 90 % of stream bitrate | 5 000 | `tools/load_test.py` (several load hosts) | CDN not set up |
| M11 | **Cost per broadcast hour** | (LLM + TTS + infra) ÷ hours aired | Within budget agreed in Appendix A | `Store.usage_summary()` (`usage_events`) | Infra cost needs billing export |

## Reporting

- Weekly: M1, M4, M5, M7, M8 into the ENG-150 validation sheet.
- Per phase exit: see `phase-exit-checklists.md`.
- A metric without a measurement source is **not** reported as met.

## Sign-off

| Role | Name | Date |
|---|---|---|
| Product owner | | |
| Client | | |
