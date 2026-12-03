# Decision records and policies

Every document here is a **DRAFT** until the named role signs it off. Engineering prepared the
options, the facts about this codebase and the measurement methods; the decisions themselves
belong to the product owner, the client (Mukil Mathi FM) and, for legal items, qualified counsel.
Nothing here is legal advice.

| Doc | Task | Sign-off |
|---|---|---|
| [ADR-0001 Language, station name, audience](ADR-0001-language-station-audience.md) | ENG-011 | Product owner + client station head |
| [ADR-0002 Music source and licensing route](ADR-0002-music-source-licensing.md) | ENG-012 | Product owner + client + media-law counsel |
| [ADR-0003 TTS and LLM selection (results record)](ADR-0003-tts-llm-selection.md) | ENG-013, ENG-014 | Tech lead + program head |
| [Success metrics](success-metrics.md) | ENG-015 | Product owner |
| [Music licensing checklist (India)](music-licensing-checklist.md) | ENG-110 | Media-law counsel |
| [AI disclosure](ai-disclosure.md) | ENG-111 | Product owner + counsel |
| [Privacy and data retention](privacy-data-retention.md) | ENG-113 | Data-protection owner + counsel |
| [Safety policy](safety-policy.md) | ENG-114 | Program head + product owner |
| [Phase exit checklists + risk review](phase-exit-checklists.md) | ENG-016, ENG-049, ENG-076, ENG-089, ENG-106, ENG-151 | Tech lead + product owner |
| [Metrics validation template](metrics-validation-template.md) | ENG-150 | Product owner |

## Format

ADRs use: Status · Context · Options · Recommendation · Consequences · Open questions · Sign-off.
When a decision is made, change the status to `Accepted (YYYY-MM-DD, name, role)` and do not delete
the rejected options. A later change gets a new ADR that supersedes the old one.

## Tools that produce the evidence

| Evidence | Tool |
|---|---|
| TTS ratings (20 scripts × engines, blind) | `tools/tts_bakeoff.py` |
| LLM pass rate / latency / blind A/B | `tools/llm_eval.py` |
| 10-minute demo clip + cue sheet | `tools/make_demo_clip.py` |
| 24 h / 72 h dead-air and stability | `tools/soak.py` (`--simulate`, `--stream`), `orchestrator/probe.py` |
| Listener load | `tools/load_test.py` |
| Weekly listening panel | `tools/listening_panel.py` |
| Live-call latency budget | `python -m realtime.latency` (simulation) + `realtime.latency.LatencyTracker` on real adapters |
