# ADR-0001 — Language, station name and target audience (ENG-011)

**Status:** DRAFT – requires sign-off by the product owner and the Mukil Mathi FM station head.
**Referenced by:** Persona Bible (ENG-010, `docs/persona_bible.md`), TTS bake-off (ENG-013,
`tools/templates/tts_bakeoff.example.yaml`), LLM evaluation (ENG-014, `tools/llm_eval.py --language`),
pronunciation lexicon (ENG-032, `content/lexicon/`), language quota (ENG-023, selector config).

## Context

- The first deployment replaces the RJ/voice component of the client's FM station, **Mukil Mathi FM**
  (`docs/tasks/client_fm_integration_task.md`). The client keeps its station name, brand and licence;
  AI-RJ hosts selected 1-hour programs.
- The client's audience language and listening habits are unknown until Discovery (ENG-200 – ENG-205).
  The station name strongly suggests a Tamil-speaking audience.
- What the codebase supports today: per-program language and voice (`content/programs.yaml`,
  `content/voices.yaml`: `nila_en` = en-IN-NeerjaNeural, `nila_ta` = ta-IN-PallaviNeural),
  `RJ_LANGUAGE` for the legacy single-language path, en/ta/hi blocklists, Tamil and Hindi consent prompts
  in `realtime/consent.py`, a danda-aware sentence chunker.

## Options

| | A. Tamil | B. Tamil-English mix ("Tanglish") | C. English (Indian) | D. Per-program choice |
|---|---|---|---|---|
| Fit with a Tamil FM audience | Best for older / rural listeners | Matches urban Tamil FM style | Narrow (metro, young) | Each program fits its slot |
| TTS quality today | Fewer good neural voices; names and loan-words need a lexicon | Hardest: voices switch accent mid-sentence; needs bake-off evidence | Best (many mature voices) | Mix |
| LLM quality | Good with strong models; weaker small/self-hosted models | Code-mixing quality varies most between models | Best | Mix |
| Guardrails | Tamil blocklist needs native review | Both lists apply | Most mature | Both |
| Human review load | High at first (native reviewers needed) | High | Low | Medium |

## Recommendation (engineering view, to be confirmed)

**D — per-program language**, starting with:
- Morning and drive programs: **B (Tanglish)**, if the bake-off shows a voice that handles mixing acceptably
  (≥ 3.5/5 naturalness from ≥ 10 Tamil-speaking raters); otherwise Tamil with English song titles.
- Talk/late-night program: **A (Tamil)**.
- No English-only program unless the client's audience data asks for it.
- **Station name:** the client's existing name, *Mukil Mathi FM*; the AI host keeps its on-air handle
  (e.g. "Nila") and is disclosed as AI (see `ai-disclosure.md`).
- **Target audience:** the client's existing FM audience in its coverage area (to be quantified in
  Discovery: age bands, share of Tamil-only listeners, top dayparts).

## Consequences

- ENG-013 must test Tamil and Tanglish scripts (the example config has 20 such scripts).
- ENG-014 must run `llm_eval.py --language "Tamil-English (Tanglish)"` and a native-speaker blind A/B.
- The Tamil blocklist and the pronunciation lexicon need a native reviewer before launch.
- Listening panel (ENG-137) must include Tamil-speaking raters and report per language.

## Open questions

1. Audience data from the client (survey / ratings): share of listeners preferring Tamil-only?
2. Does the client have house style rules for English usage on air?
3. Should song titles be read in the original script or transliterated?

## Sign-off

| Role | Name | Decision | Date |
|---|---|---|---|
| Product owner | | | |
| Client station head (Mukil Mathi FM) | | | |
