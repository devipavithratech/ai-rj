# Privacy and data-retention policy (ENG-113)

**Status:** DRAFT – requires sign-off by the data-protection owner and counsel. India's Digital Personal
Data Protection Act, 2023 (DPDP) and its rules, and GDPR for any EU listeners, must be confirmed by
counsel as applicable; this draft is an engineering proposal, not legal advice.

## Personal data we handle

| Data | Source | Purpose | Where stored |
|---|---|---|---|
| Listener first name + message (dedications/requests) | Web form / WhatsApp / SMS (ENG-070–073) | Read on air after moderation | `listener_requests` table |
| Contact (phone / email) if given | Same | Reply / prize contact only — never read on air | `listener_requests.contact` |
| Voice notes | Listener uploads (ENG-073) | Possible airing after consent + moderation | Audio files referenced by `listener_requests.audio_path` |
| Live-call audio + transcripts | Phone-in / WebRTC (ENG-080–088) | Live conversation, broadcast delay | In memory (delay line); consent answer WAV in `consent_dir` |
| Consent records | Spoken / written consent | Proof of consent | `consent_records` table + consent audio |
| Moderation / escalation records | Guardrails | Safety, audit | `moderation_events`, `escalations` |
| Listener counts (aggregate) | Icecast stats | Analytics | `analytics_samples` (no personal data) |
| IP addresses | Icecast access logs | Operations, abuse prevention, listening time | Server logs |

## Rules

1. **Minimise:** collect first name + message only; contact details optional and never aired.
   `guardrails.sanitize.sanitize_listener_text` strips phone numbers, emails, addresses and URLs before
   any text reaches the LLM.
2. **Consent:** a clear notice on every submission channel ("your first name and message may be read on
   air; we delete it after N days"). Voice notes and calls need explicit consent (`realtime/consent.py`
   for calls). No caller audio airs without a stored consent record.
3. **Purpose limitation:** listener data is used only to produce the program and for safety follow-up.
   It is not used to train models, and it is not sent to third parties except the processors below.
4. **Processors:** LLM provider (scripts contain sanitised first names/messages), TTS provider (the
   spoken text), ASR provider (live-call audio). Check each provider's data-retention and training
   terms; prefer zero-retention options.

## Retention schedule (proposed)

| Data | Keep for | Mechanism | State |
|---|---|---|---|
| Listener requests + contact + moderation rows | **30 days** after receipt | `Store.purge_listener_data(30)` (daily job) | Function exists; schedule the job (cron / k8s CronJob) |
| Voice notes | **30 days** | Same purge deletes `audio_path` files | Exists |
| Resolved escalations | 30 days after resolution | Same purge | Exists |
| Open escalations (e.g. self-harm) | Until resolved, then 30 days | Manual review | — |
| Live-call audio (delay line) | Not stored (memory only, ≤ 30 s) | `realtime/delay.py` | By design |
| Consent records + consent recording | Life of the consent + **1 year** (proof) | Needs a separate purge for `consent_dir` WAVs | **Gap** — not implemented |
| Rendered RJ audio | `KEEP_HOURS` (default 2 h) | `Station.janitor()` | Exists |
| Play logs (no personal data) | As required by licensing reporting (e.g. 3 years — confirm) | — | Policy only |
| Icecast access logs (IP) | 30 days, then aggregate | logrotate | Ops to configure |
| Backups | 30 days rolling (so purged data disappears from backups within 30 days) | `scripts/backup.sh` | Verify rotation |

## Data-subject requests

Access / deletion requests go to <privacy contact>. Deletion = remove rows matching the person's
contact/name from `listener_requests`, consent records (unless needed as legal proof — document why),
and their audio files; record the action in `audit_log`.

## Sign-off

| Role | Name | Date |
|---|---|---|
| Data-protection owner | | |
| Counsel | | |
