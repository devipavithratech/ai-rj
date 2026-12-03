# Remaining Tasks: Why They Are Not Complete

**Project:** AI Radio Jockey (AI-RJ)
**Based on:** `docs/tasks/progress.md` (assessment 2026-10-09: 78 Completed, 42 Partially Implemented), checked against the code on 2026-10-10
**Detailed per-task plans:** `docs/tasks/incomplete_tasks_analysis.md` (the "How to implement" and "What is needed" parts are still valid; some "Why not complete" texts there predate the 2026-10-09 update)

**Path shorthand:** `<POC>` = `ai-rj-poc-implementation-assets/architecture/station-orchestrator-poc/ai_rj_station`

---

## 1. Short answer

For almost every remaining task, the code is written. The tasks stay at Partially Implemented because their acceptance criteria ask for evidence that code alone cannot produce:

- **A decision or a signature** from the client, the program head or a legal advisor.
- **Real people**, such as listeners rating audio or pilot users sending requests.
- **Paid or external services**, such as a hosted LLM, a CDN, a VM, a cluster, a phone number or mobile devices.
- **Calendar time** on an always-on server: 24 hours, 72 hours or a full week.

Nine tasks also have engineering work that can be done now, on a developer machine, with no outside dependency. They are listed first (Section 2), because they are the quickest progress.

## 2. Work that can be done now (checked in the code)

| Task | Real reason it is not complete | What to do | Effort |
|---|---|---|---|
| **ENG-100** Rate limiting, WAF, CAPTCHA | `REQUIRE_CAPTCHA` and `TURNSTILE_*` are not passed to the `api` service in `<POC>/docker-compose.yml`, so the deployed stack cannot require CAPTCHA even though the API supports it. The rate limits have never been load-tested. | Pass the variables through in compose. Write a k6 or vegeta script that checks the 429 responses and that the WAF still blocks SQL injection and XSS under load. | 1 day |
| **ENG-073** Voice notes with ASR | The code path exists: `<POC>/api/api_intake.py` `transcribe()`, switched on by `VOICE_NOTE_ASR`. But `faster-whisper` appears only as a comment in `orchestrator/requirements.txt`, so it is not installed in any image and transcription silently does nothing. | Add `faster-whisper` to the API image and set `VOICE_NOTE_ASR=faster-whisper`. Run `tools/asr_bench.py` (EN/TA) and add a test with a fixed audio file. | 1–2 days |
| **ENG-076** Phase 3 exit (rejected-after-air below 1 %) | There is no "flag a segment after it aired" action anywhere in `orchestrator/` or `api/`. The rejected-after-air rate cannot be measured, even with real listeners. | Add the flag action (API route, admin button, audit row) and a report query for dedications per day and the rejected-after-air rate. | 1–2 days |
| **ENG-064** Alert rules | Only 2 of the 20 rules have fired in a test. There are no rule unit tests: `ops/prometheus/` has only `alerts.yml` and `prometheus.yml`. | Add `promtool test rules` with synthetic data so every rule is proven to fire, and run it in `ops/check_configs.sh`. Real paging still needs an account (Section 3). | 1–2 days |
| **ENG-063** Metrics, dashboards, logs | Nobody has looked at the Grafana panels or tried a Loki log search. | Start the `ops` and `logs` profiles locally and record screenshots in a report. Sentry needs only a free account. | 1 day |
| **ENG-098** Object storage | Segment publishing works against a real MinIO, but the whole station has never run with `STORAGE_BACKEND=s3`. | Run `--profile storage` with a short render soak and record the result. | 0.5 day |
| **ENG-124** API ↔ frontends | The 20 browser checks ran against `vite preview`, never against the nginx-served stack (its proxy, CSP and SSE buffering). | Point the same headless-Chrome checks at `http://localhost/`. | 0.5 day |
| **ENG-102** Multi-station, personalisation | Not built. `station_id` in the code is only a clock-slot type. There is no `STATION_ID` setting, no per-station data separation and no second Liquidsoap/orchestrator pair. | Build multi-station: a station-scoped config, data and mount, and a second compose pair. Personalisation needs a product decision on scope first. | 1–2 weeks |
| **ENG-080** WebRTC voice agent | `realtime/livekit_agent.py` has never run. | LiveKit runs locally (`livekit-server --dev` in Docker), so no account is needed. Join from a browser and measure turn-taking and barge-in. The bridge into Liquidsoap's harbor input is also not built yet. | 2–4 days |

Closing the first four would move about 3–4 tasks to Completed.

## 3. Blocked outside engineering

| Root cause | Tasks | Why code cannot close them | What unblocks them |
|---|---|---|---|
| **Client, product or legal decision / sign-off** | ENG-010, 011, 012, 015, 016, 110, 112, 151 | The criteria say "approved", "signed" or "route chosen". The language and station name (ENG-011) block the persona, TTS, LLM and the demo clip. Music licensing (ENG-110) takes weeks to months. | A client meeting on ADR-0001/0002 and the success metrics; a media-law advisor; start licensing first |
| **Real people rating audio** | ENG-013, 137, and the blind test in ENG-014 | Need 10 or more listeners from the target audience. Ratings cannot be simulated. | Recruit a listening panel (about 30–45 minutes each per session) |
| **No hosted LLM credit** | ENG-014, 082, 089, 131 | The only real-model runs used local Ollama. It passed the fact checks in 4 of 20 contexts, and its first-token p95 was 5.6 s against a budget of 700 ms or less. The Claude adapter has never been called for real. | One API key with about USD 20–50 of credit |
| **Wall-clock time on an always-on host** | ENG-049 (24 h), 135 and 068 (72 h), 150 (one week) | A laptop that sleeps cannot run them. They also need the listener probe on a different machine. | The VM from ENG-141, then let the runs finish |
| **Paid or external infrastructure** | ENG-065 (probe on another host), 086 (SIP number), 091 and 123 (CDN), 090, 092 and 094 (mobile devices, app-store accounts, a private fdk-aac build), 095 (public HTTPS address), 099 (production Vault), 104 (GPU), 106 and 136 (5k listeners, about 640 Mbps), 141 (VM), 142 (Kubernetes cluster) | The code and configuration exist. The criteria need them to run on real infrastructure. | Budget and accounts: a VM, a domain with TLS, a CDN, a Sentry project, a paging tool, a phone number, test devices |
| **Depends on other tasks** | ENG-081 (needs an ASR vendor or GPU), 089 (needs 080, 081 and 082) | They close once their dependencies close. | — |

## 4. Root cause behind Section 3

Everything in Section 3 traces back to four inputs. Without them, these tasks cannot reach Completed:

1. **Client decisions:** language and station name, then music source, then persona sign-off.
2. **Budget and accounts:** a hosted LLM key, a VM with a domain, a CDN, Sentry and paging, a SIP provider, and Apple and Google developer accounts.
3. **People:** a listening panel, a media-law advisor, a moderator for the pilot and an on-call owner.
4. **Calendar time:** 24 hours, then 72 hours, then a measured week, plus the licensing lead time.

## 5. Recommended order

| Step | Work | Owner |
|---|---|---|
| 1 | Section 2 items: CAPTCHA pass-through, faster-whisper, the after-air flag, promtool rule tests, Grafana/Loki checks, an S3 run and nginx browser checks | Engineering |
| 2 | Ask for the four inputs in Section 4 now, because licensing and accounts have lead time | Tech lead and product owner |
| 3 | Hosted LLM key → ENG-014, 131, 082, 089 | Engineering |
| 4 | VM and domain → ENG-141, 065, 049, then 135/068, then 150 | Ops |
| 5 | Decisions and panel → Phase 0 (ENG-010 to 016), ENG-137 | Client and engineering |
| 6 | Scale: CDN, mobile, Kubernetes, Vault, load test, directories, multi-station | Full team |
| 7 | Phase sign-off (ENG-151) | All stakeholders |
