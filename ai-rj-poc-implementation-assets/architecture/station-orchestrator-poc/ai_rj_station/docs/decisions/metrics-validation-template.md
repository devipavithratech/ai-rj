# Success metrics validation — week of ____ (ENG-150)

**Status:** TEMPLATE – copy per validation week. Requires sign-off by the product owner.
Definitions and sources: `success-metrics.md` (ENG-015). Acceptance: all targets met over a full
week of operation (7 consecutive days, 24×7 or all scheduled AI program hours).

**Period:** ____-__-__ 00:00 → ____-__-__ 24:00 (timezone: Asia/Kolkata)
**Station / programs in scope:** ____
**Build / release:** ____ (git sha)

| # | Metric | Target | Measured | Met? | Evidence (file / query / dashboard) | Notes |
|---|---|---|---|---|---|---|
| M1 | Dead air (external) | 0 min | | ☐ | `soak.py --stream ... --hours 168` → `soak_live.jsonl` (sum `silent_s`, count `error`) | |
| M2 | Internal buffer underruns | 0 | | ☐ | status.json history / LOW BUFFER log count | |
| M3 | Average listening time | ≥ baseline +10 % | | ☐ | Icecast access log analysis | |
| M4 | Listener-rated naturalness | ≥ 4.0 (≥ 10 listeners) | | ☐ | `listening_panel.py week.csv --out report.md` | |
| M5 | Moderation-fail-after-air | 0 | | ☐ | `Store.escalations()` with `source="post_air"` | |
| M6 | Rejected-after-air (dedications) | < 1 % | | ☐ | aired requests vs post-air escalations | |
| M7 | Guardrail first-pass rate | ≥ 90 % | | ☐ | segments table | |
| M8 | Template-fallback rate | ≤ 5 % | | ☐ | status.json `template_fallbacks` / segments | |
| M11 | Cost per broadcast hour | ≤ budget | | ☐ | `Store.usage_summary(hours=168)` | |

## Incidents during the period

| When | What | Impact (dead air s / unsafe content) | Root cause | Fix / red-team case added |
|---|---|---|---|---|
| | | | | |

## Data quality checks

- [ ] External monitor ran for the whole period (no gaps > 5 min in the JSONL timestamps).
- [ ] Panel had ≥ 10 distinct listeners, including Tamil speakers for Tamil programs.
- [ ] Any metric without a measurement is marked "not measured", never "met".

## Decision

☐ All targets met — ENG-150 accepted. ☐ Not met — actions: ____

| Role | Name | Date |
|---|---|---|
| Product owner | | |
| Tech lead | | |
