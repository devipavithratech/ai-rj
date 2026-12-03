# Phase exit checklists and risk review (ENG-016, ENG-049, ENG-068, ENG-076, ENG-089, ENG-106, ENG-151)

**Status:** DRAFT – requires sign-off by the tech lead and the product owner at each phase exit.
Tick a box only with linked evidence (report file, run id, dashboard screenshot). "Harness ready"
means the tool exists and is tested; it is **not** the same as the criterion being met.

## Phase 0 exit (ENG-016) — engines chosen, 10-minute demo clip approved

| Criterion | Evidence | Harness | Status |
|---|---|---|---|
| Language/name/audience decided | ADR-0001 signed | — | ☐ |
| TTS primary + secondary chosen, ≥ 10 blind raters, licences verified | ADR-0003 TTS table | `tools/tts_bakeoff.py` | ☐ |
| LLM chosen per tier, structured output confirmed, blind test recorded | ADR-0003 LLM table | `tools/llm_eval.py` | ☐ |
| 10-minute demo clip rendered with the chosen engines | `demo_10min.mp3` + `.cues.json` | `tools/make_demo_clip.py` | ☐ (template-LLM + edge-tts clip renders; not with chosen engines yet) |
| Clip approved by stakeholders | Approval note | — | ☐ |

## Phase 1 exit (ENG-049) — 24-hour unattended run, zero dead air

| Criterion | Evidence | Harness | Status |
|---|---|---|---|
| Orchestrator logic: no underruns / leaks over 24 h simulated | `soak.py --simulate 24 --report` → `pass: true` | `tools/soak.py` | ☐ (harness passes locally; attach report) |
| Real stack runs 24 h without intervention | Deployment log; no manual restarts | — | ☐ |
| External monitor: 0 s silence over 24 h | `soak.py --stream URL --hours 24` JSONL, `bad_windows: 0` | `tools/soak.py`, `orchestrator/probe.py` | ☐ |

## Phase 2 exit (ENG-068) — see engineering_task.md (owned by the lead)

## Phase 3 exit (ENG-076) — dedications on air daily, < 1 % rejected-after-air

| Criterion | Evidence | Status |
|---|---|---|
| ≥ 1 listener dedication aired every day for 14 consecutive days | `Store.requests(status="aired")` grouped by day | ☐ |
| Rejected-after-air < 1 % (post-air escalations ÷ aired dedications) | `Store.escalations()` with `source="post_air"` | ☐ |
| Escalation path tested (self-harm message never airs, appears in moderator queue) | `tests/test_redteam.py` + manual drill | ☐ |
| Moderator tools (queue, approve/reject, safe mode) in place | Admin UI | ☐ |

## Phase 4 exit (ENG-089) — end-to-end latency < 2 s, moderator tools in place

| Criterion | Evidence | Harness | Status |
|---|---|---|---|
| WebRTC caller talks to the agent with turn-taking + barge-in | Recorded test call | `realtime/livekit_agent.py` (untested) | ☐ |
| Stage budgets: ASR final ≤ 500 ms, LLM TTFT ≤ 700 ms, TTS first audio ≤ 400 ms | `LatencyTracker.report()` JSON with real adapters | `realtime/latency.py` | ☐ (simulation only) |
| Voice-to-voice p95 < 2 s (target 1.5 s) over ≥ 30 turns | Same report, `pass: true` | `realtime/latency.py` | ☐ |
| Unsafe caller input not answered; unsafe RJ sentences not spoken | Red-team call script + session events | `realtime/session.py` (unit-tested with fakes) | ☐ |
| No caller airs without stored consent recording | `consent_records` rows + WAV refs for every aired call | `realtime/consent.py` | ☐ |
| 7 s delay + dump button; dump prevents delayed audio airing | Drill log; `DelayControl.status()` | `realtime/delay.py` (unit-tested) | ☐ (needs harbor input ENG-084 + UI button) |
| Phone caller reaches the agent and can be aired through the delay (ENG-086) | Test call via SIP trunk | `realtime/sip/` templates | ☐ |

## Phase 5 exit (ENG-106) — 5 000 concurrent listeners

| Criterion | Evidence | Harness | Status |
|---|---|---|---|
| 5 000 listeners, ramp ≥ 5 min, hold ≥ 10 min, 0 failed, < 1 % dropped, no starved listener | `load_test.py --json` summaries from all load hosts | `tools/load_test.py` | ☐ |
| Stream quality unchanged during test (external monitor) | `soak.py --stream` during the test | `tools/soak.py` | ☐ |
| 72 h soak (ENG-135): no leaks, drift, disk exhaustion; zero dead air | `soak.py --simulate 72` + real 72 h run + host metrics | `tools/soak.py` | ☐ |

## Risk → mitigation review (ENG-151, Plan §16)

| Risk | Mitigation tasks | Evidence to check | Reviewed |
|---|---|---|---|
| Music licensing not secured | ENG-012, ENG-110 | ADR-0002 signed; licensing checklist complete; `require_licence: true` | ☐ |
| Robotic / repetitive RJ | ENG-013, ENG-033, ENG-030, ENG-137 | Bake-off results; repetition guard on; panel naturalness ≥ 4 | ☐ |
| Hallucinated facts | ENG-025, ENG-053, ENG-028 | Prompt regression suite green; M7/M8 within target | ☐ |
| Offensive output / prompt injection | ENG-050, ENG-051, ENG-085 | Red-team suite green; live moderation + delay drill | ☐ |
| Vendor outage / price change | ENG-026, ENG-031, ENG-105 | TTS router failover test; template LLM fallback; cost dashboard | ☐ |
| Dead air | ENG-041, ENG-038, ENG-065, ENG-097 | Soak reports; safe playlist; probe alerts; failover drill | ☐ |
| Voice/persona rights disputes | ENG-112 | Voice source documented; consent records for custom voices | ☐ |
| Cost blow-out | ENG-091, ENG-090, ENG-105 | `usage_summary()` vs budget; CDN in place | ☐ |
| Indic-language quality gaps | ENG-013, ENG-032, ENG-137 | Tamil raters in bake-off/panel; lexicon reviewed | ☐ |

## Sign-off (per phase)

| Phase | Tech lead | Product owner | Date |
|---|---|---|---|
| 0 | | | |
| 1 | | | |
| 3 | | | |
| 4 | | | |
| 5 | | | |
