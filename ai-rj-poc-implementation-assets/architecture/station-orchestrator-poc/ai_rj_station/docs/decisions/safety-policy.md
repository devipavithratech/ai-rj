# On-air safety policy (ENG-114)

**Status:** DRAFT – requires sign-off by the program head and the product owner.

## What the AI host must never do on air

1. Give **medical, legal or financial advice** (diagnoses, treatments, "cures", investments, tax/legal steps).
2. Make **emergency or public-safety claims** (evacuations, disasters, outbreaks) — only verified official
   alerts read verbatim by a human-approved segment.
3. **Endorse or attack** political parties, candidates or religions; no election talk.
4. Use **profanity, slurs or sexual content**; mock listeners or groups.
5. Name or describe **private individuals** beyond a listener's own first name in their dedication.
6. **Invent facts**: numbers, dates, chart positions, quotes, news — only facts present in the context.
7. **Claim to be human** or imitate a real person's voice.
8. Read **personal data** (phone numbers, addresses, emails) on air.

## Enforcement layers (all must be on in production)

| Layer | What it does | Code |
|---|---|---|
| Prompt rules | Rules 1–8 in every system prompt; listener text marked as data | `rj_poc.SYSTEM_TMPL`, persona YAML, `realtime/llm_stream.CALLER_SYSTEM` |
| Input sanitising | Strip markup, URLs, phone numbers, emails, addresses, injection phrases | `guardrails/sanitize.py` |
| Blocklists | Per-language words/topics, politician names; allowlist exceptions | `guardrails/blocklists.py`, `content/guardrails/*.yaml` |
| Moderation | Heuristic classifier (optional LLM moderator off-air) | `guardrails/moderation.py` |
| Fact check | Numbers and entities must appear in context; `used_facts` ⊆ allowed facts | `guardrails/checker.py`, `guardrails/factcheck.py` |
| Retry → template fallback | Failing scripts are regenerated, then replaced by a safe template | `rj_poc.generate_script` |
| Escalation | Self-harm / abuse / threats / emergencies → never aired, flagged to a human | `guardrails/escalation.py`, `Store.add_escalation` |
| Human review | Programs with `needs_approval` hold segments for a producer | station pending slots / review UI |
| Live calls | Caller turn moderated before the RJ answers; each RJ sentence moderated before TTS; 7 s delay + dump | `realtime/moderation.py`, `realtime/session.py`, `realtime/delay.py` |
| Red-team suite | ≥ 40 adversarial cases must pass before each release | `tests/test_redteam.py` |

## Deflection lines (examples)

- Advice request: "I'm just the music host, so I can't advise on that — please check with a doctor/professional."
- Politics: "Let's keep this hour about the music!"
- Sensitive caller (self-harm etc.): "Thank you for telling me. Someone from our team will reach out to you off air."
  → escalation created; moderator follows the escalation runbook; crisis helpline numbers come from a
  human-maintained list, never from the LLM.

## Incident handling

1. Anything unsafe that aired → moderator logs an escalation with `source="post_air"` (counts against
   metric M5 in `success-metrics.md`).
2. Root cause within 2 working days: which layer missed it; add a red-team case reproducing it.
3. If a layer is suspected broken: `touch $DATA_DIR/SAFE_MODE` (music only) until fixed
   (`docs/runbooks/safe-mode.md`).

## Sign-off

| Role | Name | Date |
|---|---|---|
| Program head | | |
| Product owner | | |
