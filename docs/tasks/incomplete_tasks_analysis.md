# Incomplete Tasks: Reasons, Implementation Plan and Requirements

**Project:** AI Radio Jockey (AI-RJ)
**Based on:** `docs/tasks/progress.md` (assessment 2026-10-08, second pass) and `docs/tasks/engineering_task.md`
**Prepared:** 2026-10-09
**Scope:** the 46 tasks marked **Partially Implemented**. No task is Not Started or In Progress.

**Path shorthand:** `<POC>` = `ai-rj-poc-implementation-assets/architecture/station-orchestrator-poc/ai_rj_station`

> **Note on the working tree.** Since the 2026-10-08 assessment, there is uncommitted work in `<POC>` that touches several of these tasks: A/B persona versions (`api/admin_personas.py`, `web/src/admin/tabs/PersonaVersions.jsx`, `tests/test_persona_versions.py`), a Liquidsoap loudness target of -15 LUFS, LLM/TTS latency and error-rate stats (`orchestrator/call_stats.py`), an Alertmanager config renderer (`ops/alertmanager/entrypoint.sh`), a CDN nginx config (`ops/cdn/nginx.conf`) and an ASR benchmark (`tools/asr_bench.py`). This work is not committed or re-verified, and `progress.md` does not count it yet. Each task below says where this applies.

> **Update 2026-10-09 (later the same day).** Step 1 of the recommended order (Section 3) has been carried out. Details are in `progress.md`.
>
> | Task | Result | Status now |
> |---|---|---|
> | ENG-061 | A/B persona versions verified (tests; API on the live stack) | **Completed** |
> | ENG-066 | Silence drill re-run: -15.9 LUFS through the drill window | **Completed** |
> | ENG-105 | LLM tokens and Icecast bandwidth (estimated) in the usage view | **Completed** |
> | ENG-140 | Nine services healthy; a repeated `./airj start` recreates nothing (cause: build provenance timestamps) | **Completed** |
> | ENG-098 | Rendered segments published to S3/MinIO; checked against a real MinIO. Remaining: run the full station with `STORAGE_BACKEND=s3` | Partially Implemented |
> | ENG-091 | HLS sequence now survives Liquidsoap restarts (verified live). Remaining: a real CDN | Partially Implemented |
> | ENG-102 | Paid sponsor reads labelled on air and in metadata. Remaining: multi-station, personalisation | Partially Implemented |
> | ENG-063 | Plan's LLM/TTS latency and error-rate metrics now exported. Remaining: Grafana/Loki/Sentry checks | Partially Implemented |
>
> Totals: **78 Completed, 42 Partially Implemented**. The task sections below still describe the state before this update. For the four completed tasks, ignore their sections; for the other four, only the "Remaining" items in the table are still open.

---

## 1. Summary: why 46 tasks are not complete

The code for most of these tasks is written. They stay at Partially Implemented because their acceptance criteria (AC) need something code alone cannot provide. There are six kinds of blocker:

| # | Blocker | What is missing | Tasks |
|---|---|---|---|
| A | **Decisions and sign-offs** | A person with authority (client, program head, legal, stakeholders) has to choose or approve | ENG-010, 011, 012, 015, 016, 076, 110, 112, 150, 151 |
| B | **Human evaluation** | Real listeners have to rate audio | ENG-013, 014 (blind test), 137 |
| C | **Long real-world runs** | Wall-clock time on the real stack: 24 h, 72 h, a full week | ENG-049, 068, 135, 150 |
| D | **External infrastructure and accounts** | Public host, CDN, cloud VM, k8s cluster, SIP provider, ASR vendor, production Vault, MinIO/S3, Sentry, paging, mobile devices, app-store accounts | ENG-063, 064, 065, 080, 081, 086, 090, 091, 092, 094, 095, 098, 099, 100, 104, 106, 124, 136, 140, 141, 142 |
| E | **A fast hosted LLM** | API credit for a hosted model (for example Claude). The local Ollama model was too slow (first token p95 5.6 s) and too inaccurate (4 of 20 contexts passed fact checks) | ENG-014, 082, 089, 131 |
| F | **Small code gaps** | Code changes that can be made now | ENG-061, 066, 098, 102, 105, 123 (HLS row), 140 (service count, restarts) |

**Critical path.** Most blockers trace back to a few inputs. If these arrive, most of the 46 tasks can close:

1. **Client decisions:** language, station name, music source, persona sign-off (ENG-011 → 010 → 012/110).
2. **Budget and accounts:** hosted LLM API key, TTS vendor key, cloud VM/cluster, CDN, domain + HTTPS, SIP provider, Sentry, paging tool.
3. **People:** 10+ listeners for the bake-off and weekly panel; a media-law advisor; an on-call owner.
4. **Calendar time:** 24 h + 72 h + 1 week of runs on the deployed stack.

---

## 2. Task-by-task analysis

Each task has four parts:
- **Why not complete:** the AC that is not met.
- **How to implement:** the steps to close it.
- **What is needed:** people, infrastructure, accounts, money, data.
- **Done when:** the evidence to record in `progress.md`.

---

### Phase 0 – Discovery

#### ENG-010 – Persona Bible
- **Why not complete:** `docs/persona_bible.md` and `content/personas/rj_nila.yaml` / `rj_arjun.yaml` fill all eight template fields and feed the system prompt. The AC asks for an **approved** document, and nobody has approved it. It also depends on ENG-011 (language), which is undecided.
- **How to implement:**
  1. Close ENG-011 first so the persona's language mix is fixed.
  2. Review the bible with the program head/client: name, voice character, daypart moods, 3–5 catchphrases, taboos, knowledge boundaries, disclosure.
  3. Make the edits in the YAML (the system prompt is generated from it by `Persona.system_prompt`) and regenerate `persona_bible.md`.
  4. Render 5–10 sample links per daypart with the chosen LLM/TTS so reviewers hear the persona instead of only reading it.
  5. Record the approval (name, date, version) in the bible header or in `docs/decisions/`.
- **What is needed:** program head/client time (one review meeting + one round of edits); a content/persona writer (0.5 FTE per the plan); ideally the chosen TTS voice (ENG-013).
- **Done when:** signed-off version recorded; the persona file used in production matches the approved text.

#### ENG-011 – Language, station name and target audience
- **Why not complete:** `ADR-0001-language-station-audience.md` is a draft with options. This is a business decision and nobody has made it.
- **How to implement:**
  1. Give the client the ADR with a recommendation and audio samples of each option (Tanglish / Hindi-English / English) from `tools/tts_bakeoff.py`.
  2. Get the decision on language(s), station name, target audience (age, region, dayparts) and whether code-mixing is allowed.
  3. Change the ADR status to *Accepted* and set the defaults in `content/programs.yaml` and `station.yaml`.
- **What is needed:** a client/product-owner decision. No engineering cost.
- **Done when:** ADR marked Accepted with date and approver; ENG-010, 013 and 014 reference it.
- **Why it matters:** this blocks ENG-010, 013, 014, 016 and the lexicon and blocklist scope.

#### ENG-012 – Music source and licensing route
- **Why not complete:** `ADR-0002` is a draft. No route is chosen and no licensing conversation has started. The demo library is synthetic.
- **How to implement:**
  1. Choose between (a) licensed commercial catalog (India: IPRS + PPL + label deals; other regions: SoundExchange/ASCAP/BMI/PRS) and (b) a royalty-free / commercially licensed catalog as fallback or launch option.
  2. Contact the collecting societies / catalog vendor and record the first contact date and the expected terms.
  3. Define the `license_ref` format (for example `PPL-2026-xxxx` or `vendor:track-id`) and licence expiry handling. The code already enforces `require_licence` and flags expired licences at ingest.
  4. Mark the ADR Accepted.
- **What is needed:** a business owner, a media-law advisor (part-time), a licensing budget (often the largest running cost, per Appendix A), and a real catalog to ingest.
- **Done when:** route documented, conversation started or royalty-free catalog contracted, and the `license_ref` format defined.

#### ENG-013 – TTS bake-off
- **Why not complete:** `tools/tts_bakeoff.py` with 20 scripts and a blind sheet exists, but it only ran with edge-tts. The AC needs **3–4 engines rated blind by 10+ listeners** and **licence verification notes**.
- **How to implement:**
  1. Choose 3–4 candidates once the language is set (ENG-011). For example: Azure Neural (has SSML express-as), ElevenLabs, an Indic engine (Sarvam / AI4Bharat Indic Parler-TTS), and one self-hostable engine (Piper / Kokoro / XTTS-class).
  2. Add any missing adapters under `orchestrator/tts/` (Azure, ElevenLabs and Piper exist; add Sarvam/Indic Parler if chosen) and run the bake-off: 20 scripts × each engine, file names randomised.
  3. Run a blind panel with 10+ listeners from the target audience using `tools/listening_panel.py` and the CSV template. Rate naturalness, warmth, pronunciation of names and loan-words, and stamina (a 5-minute continuous sample).
  4. Check each engine's commercial-use licence and current price per million characters, and write it down.
  5. Pick primary + secondary and set them in `content/voices.yaml`. Record the result in `ADR-0003-tts-llm-selection.md`.
- **What is needed:** API keys and a small budget for each paid engine (bake-off volume is tiny, roughly USD 10–50); 10+ listeners (~30–45 min each); a GPU or patience for self-hosted engines; licence review.
- **Done when:** ratings CSV committed, averages per engine, primary/secondary chosen with licence notes.

#### ENG-014 – LLM selection and multilingual evaluation
- **Why not complete:** `tools/llm_eval.py` exists. Only local Ollama llama3 8B ran (4 of 20 contexts passed fact checks). Claude was not run because there was no API credit. There is no blind test of code-mixed scripts and no model chosen per tier.
- **How to implement:**
  1. Get API access for 1–2 hosted models (for example `claude-sonnet-5-5` for most segments, `claude-opus-5-5` for news/long-form; optionally a second vendor for comparison).
  2. Run `tools/llm_eval.py` and the regression suite in real-LLM mode (`RUN_LLM_REGRESSION=1`) over the 200 golden contexts. Record guardrail pass rate, fact-check pass rate, JSON validity, latency, and cost per segment.
  3. Generate code-mixed (Tamil-English or the chosen mix) scripts from each model, voice them with the chosen TTS, and run a blind A/B with the listening panel.
  4. Choose a model per tier (links/weather vs news/long-form) and set it in config (`llm/factory.py`).
  5. Record the result in `ADR-0003`.
- **What is needed:** hosted LLM API key and credit (eval cost is small, roughly USD 10–30; production is about USD 10–60/month per Appendix A); the listening panel; ENG-011 decided.
- **Done when:** model per tier chosen, structured-output mode confirmed on the real API, blind results recorded.

#### ENG-015 – Success metrics definition
- **Why not complete:** `docs/decisions/success-metrics.md` defines the metrics and where they are measured, but nobody has signed it off.
- **How to implement:** review targets with stakeholders (dead air = 0 min/week, average listening time target, naturalness ≥ 4/5, moderation-fail-after-air = 0). Add a numeric target for average listening time, which the plan leaves open. Mark it approved.
- **What is needed:** a stakeholder decision; a baseline target for listening time.
- **Done when:** document marked approved with all four targets numeric.

#### ENG-016 – Phase 0 exit: 10-minute demo clip
- **Why not complete:** `tools/make_demo_clip.py` rendered a real 10.2-minute clip, but with the template writer + edge-tts, not the **chosen** engines. Nobody has approved it.
- **How to implement:** after ENG-013 and ENG-014, re-run `make_demo_clip.py` with the chosen LLM + TTS + approved persona + a few real licensed (or royalty-free) tracks, then play it to stakeholders and record the approval.
- **What is needed:** ENG-010, 011, 013, 014 closed; a stakeholder review session.
- **Done when:** clip produced with the selected engines and approval recorded.

---

### Phase 1 – MVP Station

#### ENG-049 – Phase 1 exit: 24-hour unattended run
- **Why not complete:** the simulation (`soak.py --simulate 24`) and the 1-hour real render both pass, and the live stack survived kill drills. No **24-hour unattended run on real Liquidsoap + Icecast** with the external probe measuring dead air has been done.
- **How to implement:**
  1. Deploy the compose stack on a machine that stays on for 24 h, ideally the target VM (ENG-141), not a laptop that sleeps.
  2. Use the chosen LLM/TTS (or the template writer + edge-tts if Phase 0 is still open, and label the run that way).
  3. Run the external probe (ENG-065) from a **different machine** against the public stream every minute.
  4. Run `tools/soak.py --stream <url> --hours 24` as the listener-side monitor.
  5. Do not intervene for 24 h. Afterwards, collect the buffer minimum, dead-air seconds, fallback counts, QA failures and restarts into `docs/reports/soak_24h_<date>.md`.
- **What is needed:** an always-on host (VM ~USD 2–5/day), a second host for the probe, LLM/TTS credit for 24 h (roughly 1,000–1,400 segments), 1 engineer for about half a day of setup and review.
- **Done when:** report shows 24 h with zero dead air measured by the external probe.

---

### Phase 2 – Quality + Safety

#### ENG-061 – Admin: Library, Clock editor, Persona editor
- **Why not complete (at assessment):** library upload and clock editor work. The AC gap was that **A/B persona versions are not selectable**.
- **Current state:** the uncommitted working tree adds this: `persona_ab` / `persona_version` in `orchestrator/programs/registry.py` (deterministic split per assignment key), `api/admin_personas.py`, `web/src/admin/tabs/PersonaVersions.jsx` and `tests/test_persona_versions.py`. The version used is stored in `context_json.program.persona_version`.
- **How to finish:**
  1. Run `pytest tests/test_persona_versions.py tests/test_api.py` and the full suite.
  2. Browser-test the Persona Versions tab: create v2, pin v2, set a 50/50 split, confirm new scripts carry the version.
  3. Confirm that a persona change applies to the **next** generated script without a restart.
  4. Commit and update `progress.md`.
- **What is needed:** engineer time only (about half a day).
- **Done when:** tests pass; a scripted run shows both versions being assigned and recorded.

#### ENG-063 – Metrics, dashboards, logs and error tracking
- **Why not complete:** metrics exist and Prometheus scraped 7/7 targets. Three things are not verified: **Grafana panels showing every listed metric**, **Loki log search**, and **exceptions reaching a real Sentry**. Some plan metrics (`tts_latency_p95`, `llm_latency_p95`, `tts_error_rate`, `llm_error_rate`) were not exported at assessment time.
- **Current state:** uncommitted `orchestrator/call_stats.py` adds the four LLM/TTS latency and error-rate metrics through `status.json` → `api/api_metrics.py`. The Grafana dashboard and promtail are modified.
- **How to implement:**
  1. Finish and test `call_stats.py` (unit test for p95 and error-rate windows), then check the metrics appear on `/metrics`.
  2. Start the `ops` and `logs` compose profiles. Open Grafana and confirm each plan metric has a panel with data: `queue_buffer_seconds`, `silence_seconds_on_stream`, latency p95s, error rates, `moderation_reject_rate`, `listeners_current`, `stream_bitrate_out`, loudness. Screenshot the dashboard for the report.
  3. In Grafana Explore → Loki, run `{service="orchestrator"} |= "ON AIR"` and an error query to show logs are searchable.
  4. Create a Sentry project (free tier is enough), set `SENTRY_DSN` / `SENTRY_DSN_WEB`, trigger a test exception in API, orchestrator and web, and confirm all three arrive.
- **What is needed:** a Sentry account (free tier); 1 engineer for about 1 day.
- **Done when:** screenshots and Sentry event links recorded in a verification report.

#### ENG-064 – Alert rules
- **Why not complete:** 20 rules exist, but only `OrchestratorStale` and `EmergencyJingleOnAir` were fired in a staged test. The AC needs **each rule fired** and **critical alerts paging on-call**. No paging target is configured.
- **Current state:** `SilenceOnStream` now reads `silence_seconds_on_stream` pushed by `ops/probe/probe_push.py`, so the "metric nothing exports" gap is likely closed once the probe runs. Uncommitted `ops/alertmanager/entrypoint.sh` renders receiver secrets from the environment.
- **How to implement:**
  1. Choose a paging tool (PagerDuty, Opsgenie, Grafana OnCall, or at least Telegram/Slack + phone) and add the receiver with its key from a secret (`ALERT_*_FILE`).
  2. Write a staged-alert script (for example `tools/alert_drill.py`) that triggers each rule. Examples: pause the orchestrator so the buffer drops below 180 s / 60 s; inject silence; point the LLM/TTS at a dead endpoint so latency and error rates rise; push a loud test tone for loudness drift; run a reject-heavy batch for the moderation spike.
  3. For each rule record: fired (yes/no), time to fire, reached Alertmanager, paged (critical only).
  4. Optionally add `promtool test rules` unit tests with synthetic series so every rule is checked in CI as well.
- **What is needed:** a paging account (free tiers exist), an on-call owner with a phone, about 1–2 days of engineering.
- **Done when:** a drill table shows all 20 rules fired and critical ones paged.

#### ENG-065 – External listener probe
- **Why not complete:** the probe works (compose service + k8s CronJob → Pushgateway) but runs on the **same host/cluster** as the station. The AC says it must run from **outside the station host**, because a host failure would also kill the probe.
- **How to implement:**
  1. Run `ops/probe/probe_push.py` on a separate machine: a small VM in another region/provider, a GitHub Actions scheduled workflow, or a serverless cron job.
  2. Have it push to a Pushgateway or remote-write endpoint that Prometheus can reach. Better, also send a heartbeat to an external uptime service (Healthchecks.io, UptimeRobot, Grafana Cloud Synthetic) so a total station outage still alerts.
  3. Add an alert on "probe has not reported in N minutes" (dead-man's switch).
  4. Test: stop Icecast → probe fails and alerts; inject silence → probe reports silence > 5 s; healthy stream → passes.
- **What is needed:** a second host or a cron service (a few USD/month or free); a public stream URL (ENG-141); a reachable Pushgateway with auth.
- **Done when:** probe runs off-host on a schedule, and the down/silent/healthy cases are verified.

#### ENG-066 – Silence detection, emergency jingle and audio hardening
- **Why not complete:** silence replacement and the alert work. The AC gap: during the drill window, output loudness measured **-20.2 LUFS**, just outside the -20 to -12 window. Normal operation measured -19.4 to -19.7 LUFS, also close to the edge.
- **Current state:** uncommitted `station.liq` raises the default `LOUDNESS_TARGET_LUFS` to **-15**, the middle of the window.
- **How to implement:**
  1. Check the emergency jingles and the safe-backup tracks are mastered to the same target (re-run `scripts/make_station_assets.py` if needed), so the AGC (±6 dB) does not run out of range.
  2. Re-run the silence drill on the deployed Liquidsoap 2.2.4 and measure with `ffmpeg -af ebur128` on a listener capture: normal air, the drill window, and the hand-back.
  3. If still marginal, widen `gain_max` or pre-normalise the emergency material; keep true peak ≤ -1 dBTP.
  4. Re-run `ops/check_configs.sh`.
- **What is needed:** engineer time only (about half a day).
- **Done when:** drill capture shows integrated and short-term loudness within -20 to -12 LUFS through the whole window.

#### ENG-068 – Phase 2 exit: 72-hour soak + red-team
- **Why not complete:** the red-team part passes (93 cases). The **72-hour soak** has not run (ENG-135).
- **How to implement:** see ENG-135. Then sign the Phase 2 checklist in `docs/decisions/phase-exit-checklists.md`.
- **What is needed:** ENG-135 complete; stakeholder sign-off.
- **Done when:** 72-hour report + red-team report attached to the signed checklist.

---

### Phase 3 – Interaction

#### ENG-073 – Voice notes with ASR
- **Why not complete:** recorder, upload, storage, consent and moderator transcript all work. **Automatic ASR** only exists through the faster-whisper adapter, which was not installed or tested. Without ASR, a moderator has to type the transcript.
- **Current state:** uncommitted `tools/asr_bench.py` benchmarks faster-whisper (EN + TA, latency, WER/CER), and `realtime/asr.py` is modified.
- **How to implement:**
  1. Add `faster-whisper` to the orchestrator/API image (CPU `int8` with `small` is fine for 10–20 s notes; use `medium` if Tamil accuracy needs it).
  2. Run `tools/asr_bench.py --models tiny,base,small` to choose a model on the target hardware and record WER/CER for EN and TA.
  3. Wire voice-note intake: upload → background transcription job (Arq worker or thread) → `sanitize` → moderation → `listener_requests.message` filled with the transcript, status `pending`.
  4. Keep the human transcript path as a fallback when ASR confidence is low or fails.
  5. Check the original audio is only aired when a consent record exists (already enforced) and is purged after 30 days (ENG-113).
  6. Add a test with a fixed audio fixture.
- **What is needed:** faster-whisper + model download (~0.5–1.5 GB); CPU headroom or a small GPU; or a managed ASR key (Deepgram/Google/Azure) as an alternative. Also Tamil test audio.
- **Done when:** an uploaded voice note gets an automatic transcript that is moderated before any reply; the bench report is committed.

#### ENG-076 – Phase 3 exit criteria
- **Why not complete:** the checklist exists. The AC is operational: **dedications on air daily** and **< 1 % rejected-after-air**. That needs real listeners sending requests over a period, plus sign-off.
- **How to implement:**
  1. Run the station publicly (or with a pilot group of 20–50 listeners) for at least 1–2 weeks with the request form and voice notes enabled.
  2. Add a report query: dedications aired per day from `play_log`/`segments` (kind = dedication), and rejected-after-air rate = segments pulled or flagged after airing ÷ segments aired. Add a "flag aired segment" action if one does not exist, so after-air rejections can be counted.
  3. Sign the checklist.
- **What is needed:** a public stream (ENG-141), pilot listeners, a moderator to work the queue daily, 1–2 weeks.
- **Done when:** a report shows daily dedications and a rejected-after-air rate under 1 %, and the checklist is signed.

---

### Phase 4 – Live / Real-time

#### ENG-080 – WebRTC voice-agent scaffolding
- **Why not complete:** `realtime/session.py` (turn-taking, barge-in) is tested with fakes. `realtime/livekit_agent.py` has **never run** against a real LiveKit server with a real caller.
- **How to implement:**
  1. Run LiveKit locally (`livekit-server --dev` in Docker) or use LiveKit Cloud (free tier).
  2. Install `livekit-agents` with the Silero VAD plugin. Start `livekit_agent.py` with the streaming ASR (ENG-081), LLM (ENG-082) and TTS (ENG-083).
  3. Join from a browser test page (LiveKit's example frontend or a small page in `web/`) and check: the agent answers, barge-in stops TTS within ~200 ms, end-of-speech is detected in 200–400 ms.
  4. Record a short report with timings and add a smoke test that uses LiveKit's test client if practical.
- **What is needed:** LiveKit server (self-hosted container or Cloud account); ASR (ENG-081); a fast LLM (ENG-082); a microphone/headset; about 2–4 days of engineering.
- **Done when:** a real WebRTC caller talks to the agent with turn-taking and barge-in working, recorded in a report.

#### ENG-081 – Streaming ASR
- **Why not complete:** the protocol and EnergyVAD are tested. The faster-whisper and Deepgram adapters are **untested**, so partial/final latency within 200–500 ms has not been shown.
- **How to implement:**
  1. Run `tools/asr_bench.py` (uncommitted) for faster-whisper on the target hardware. On CPU, `tiny`/`base` may meet latency but not Tamil accuracy, so a GPU or a managed vendor may be needed.
  2. Get a Deepgram (or Google/Azure streaming) key and add the same bench mode for the managed adapter.
  3. Compare first-partial and final latency and WER/CER. Choose the default and record it in a report.
  4. Swap the Silero VAD in for EnergyVAD on the live path, as the plan specifies.
- **What is needed:** a GPU (24 GB class, ENG-104) or a managed ASR key (pay per minute); test speech in EN and TA.
- **Done when:** bench report shows final transcript ≤ 500 ms after end of speech with acceptable WER.

#### ENG-082 – Streaming LLM and sentence chunker
- **Why not complete:** chunker and streaming adapters exist. The real run with Ollama llama3.2:1b on a laptop gave first token p50 964 ms / **p95 5606 ms**, outside the 300–700 ms budget. The Anthropic streaming adapter has not run (no API credit).
- **How to implement:**
  1. Get hosted API access and use a fast model for the live path (for example `claude-haiku-5-5` or `claude-sonnet-5-5`; measure both).
  2. Keep the live system prompt short and use prompt caching for the persona so time-to-first-token stays low.
  3. Run `realtime/latency.py --real` with the hosted adapter, 50+ turns, and record TTFT p50/p95 and first sentence emitted.
  4. If p95 is over budget, try a smaller model, a nearer region, or a self-hosted 7–8B model on vLLM on a GPU (ENG-104).
- **What is needed:** hosted LLM API key and credit (small for tests); or a GPU for vLLM.
- **Done when:** TTFT p95 ≤ 700 ms and first sentence handed to TTS within budget, recorded in `docs/reports/`.

#### ENG-086 – Phone-in via SIP
- **Why not complete:** only config templates exist (`realtime/sip/`). There is no telephony account and no SIP→WebRTC bridge has run.
- **How to implement:**
  1. Choose a provider (Twilio, Exotel for India, or Plivo) and buy a number. Check regulatory requirements for the region (Indian numbers need KYC).
  2. Set up LiveKit SIP (`livekit-sip`) or the provider's SIP trunk → LiveKit inbound trunk + dispatch rule so a call joins a room handled by the agent (ENG-080).
  3. Handle 8 kHz narrowband: resample to 16 kHz for ASR. Either accept the "phone" sound on air or add band-limited EQ so it sounds intentional.
  4. Route caller audio through consent (ENG-088), live moderation (ENG-087) and the 7 s delay + dump (ENG-085) into the harbor input.
  5. Test with a real phone call.
- **What is needed:** telephony account + number (about USD 1–15/month + per-minute charges); KYC documents for Indian numbers; ENG-080 running; a public IP/domain for SIP signalling.
- **Done when:** a real phone caller reaches the agent and is aired through the delay with consent recorded.

#### ENG-089 – Latency budget validation and Phase 4 exit
- **Why not complete:** the measured voice-to-voice was p50 2034 ms / p95 6682 ms with a local LLM, and 840/1109 ms with the template writer. ASR was **simulated**. The AC needs **< 2 s end-to-end with real vendors**, and moderator tools in place (those exist).
- **How to implement:** close ENG-080, 081 and 082. Then run `realtime/latency.py --real` with real VAD + ASR + hosted LLM + edge/chosen TTS over 50+ turns through LiveKit, measuring mouth-to-ear (record caller audio and output with timestamps). Publish per-stage p50/p95 against the plan table and sign the Phase 4 checklist.
- **What is needed:** ENG-080/081/082 done; same accounts as above.
- **Done when:** report shows end-to-end p95 < 2 s with real vendors; checklist signed.

---

### Phase 5 – Scale + Growth

#### ENG-090 – HE-AAC output
- **Why not complete:** the second mount is **AAC-LC** ~64 kbps. HE-AAC needs `fdk-aac`, which the stock Liquidsoap image does not ship because of licensing. It has not been tested on mobile.
- **How to implement:**
  1. Build a custom Liquidsoap 2.2.4 image with ffmpeg compiled with `--enable-libfdk-aac --enable-nonfree` (or Liquidsoap's own `%fdkaac` encoder). Note: an image with nonfree fdk-aac **cannot be redistributed**, so build it privately.
  2. Change the output to `%fdkaac(aot="mpeg4_he_aac_v2", bitrate=48)` (or ffmpeg `aac_he_v2`) on `/live.aac`.
  3. Check the bitrate is 48–64 kbps with `ffprobe` and play it on Android (Chrome/ExoPlayer) and iOS (Safari/AVPlayer).
  4. Alternative without fdk: ship HLS with AAC-LC at 64 kbps and document why. That does not meet the AC literally, so it would need sign-off.
- **What is needed:** a private image build pipeline; Android and iOS test devices; licence review of fdk-aac use.
- **Done when:** HE-AAC mount plays on both mobile platforms at 48–64 kbps.

#### ENG-091 – HLS packager and CDN
- **Why not complete:** HLS works through the nginx edge and survived an Icecast crash. There is **no CDN**, and after a Liquidsoap restart the media sequence restarts without an `#EXT-X-DISCONTINUITY` tag, which can stall some players.
- **Current state:** uncommitted `ops/cdn/nginx.conf` (CDN/edge cache config).
- **How to implement:**
  1. **Discontinuity fix:** persist the last media sequence number across restarts (for example a state file in the HLS dir read at start), or let the edge rewrite the playlist and insert `#EXT-X-DISCONTINUITY` when the sequence goes backwards. Test with hls.js, Safari and ExoPlayer across a Liquidsoap restart.
  2. **CDN:** put a CDN (Cloudflare, CloudFront, Bunny, Fastly) in front of the nginx origin. Cache `.ts`/`.m4s` segments for their lifetime, cache `.m3u8` for 1–2 s, and do not cache Icecast's endless MP3 (or use a CDN that supports streaming pass-through, or relay Icecast).
  3. Test: kill Icecast → HLS listeners continue; kill the origin briefly → cached segments still serve.
- **What is needed:** a public domain + HTTPS (ENG-141); a CDN account (bandwidth about USD 0.02–0.08/GB, Cloudflare free tier possible for small scale); test devices.
- **Done when:** HLS plays via the CDN URL on hls.js and native players, survives Icecast and Liquidsoap restarts, and the CDN hit ratio is visible.

#### ENG-092 – Full listener web player
- **Why not complete:** every feature works in headless **desktop** Chrome. The AC says desktop **and mobile** browsers, and mobile was not tested.
- **How to implement:** test on real devices or a device cloud. At minimum: iOS Safari (native HLS, Media Session, autoplay rules), Android Chrome, desktop Firefox/Safari. Check play/pause, lock-screen controls, background play, request form, voice recorder (iOS MediaRecorder support and mime types), share, and RJ indicator. Fix issues found (iOS often needs a user gesture before playing and `audio/mp4` for recording).
- **What is needed:** an iPhone and an Android phone, or a BrowserStack/LambdaTest account; a public HTTPS URL, because the microphone and service worker need HTTPS.
- **Done when:** a feature × browser matrix is recorded with all passing.

#### ENG-094 – Mobile apps
- **Why not complete:** only a PWA exists. The AC requires **background playback on Android and iOS**. A PWA on iOS cannot reliably play in the background, and there are no native apps.
- **How to implement:**
  1. Decide between Flutter (one codebase) and Kotlin + Swift. Flutter fits a small team.
  2. Build a minimal app: `just_audio` + `audio_service` (Flutter), or ExoPlayer/Media3 with a foreground `MediaSessionService` (Android) and AVPlayer with the background-audio capability (iOS).
  3. Features: play HLS (fall back to MP3), now-playing over SSE/WebSocket, lock-screen metadata and art, request form (or deep link to web).
  4. Test background play, lock screen, Bluetooth/headset controls and network switching (Wi-Fi ↔ mobile data).
  5. Publish to internal testing tracks (TestFlight, Play Internal Testing).
- **What is needed:** a mobile developer (2–4 weeks for an MVP app); Apple Developer account (USD 99/year) and Google Play account (USD 25 once); a Mac for iOS builds; test devices; the public stream URL.
- **Done when:** both apps play in the background with now-playing updates on real devices.

#### ENG-095 – Third-party distribution
- **Why not complete:** the distribution kit is ready (playlists, radio-browser payload, YP listing, checklist), but the station is **not listed on any platform**. Directories need a public, stable HTTPS stream.
- **How to implement:**
  1. Finish ENG-141 + ENG-091 so there is a public HTTPS stream URL and station page.
  2. Make sure music licensing (ENG-110) covers public distribution. Directories make the station public, and TuneIn asks about rights.
  3. Submit to radio-browser.info with `tools/distribution.py --submit`, and optionally enable Icecast YP (`ICECAST_YP=1`).
  4. Apply to TuneIn (broadcaster form) and others from `docs/distribution.md` (Radio Garden, Alexa skills).
  5. Check the station plays from the directory app.
- **What is needed:** public host + domain + HTTPS; licences in place; station logo and description; a few days to weeks for directory approval.
- **Done when:** station is listed and playable on at least one platform (link recorded).

#### ENG-098 – Object storage (S3/MinIO)
- **Why not complete:** `orchestrator/storage.py` (S3/MinIO with local cache) works for the library and ingest. The station does **not publish rendered segments** through it, because the `station.py` edit was refused by the agent permission check. It has not been run against a real MinIO.
- **How to implement:**
  1. In `station.py`, after a segment passes audio QA and before `playout.push`, call `storage.put(f"segments/{segment_id}.wav", path)` (the method is in `storage.py`), keep pushing the **local cache path** to Liquidsoap so playout never waits on the network, and store the object key on the segment row.
  2. Make the janitor delete only local cache copies, not the object copy, and add a retention rule (bucket lifecycle) for old rendered segments.
  3. Make upload failure non-fatal: log it, retry later, never block air.
  4. Start the `storage` compose profile (MinIO), run a short render soak, and check objects appear and playout reads from the cache.
  5. Add a test with the moto stub that covers segment publish.
- **What is needed:** approval for the `station.py` change; MinIO (compose profile exists) or an S3 bucket; about 1 day of engineering.
- **Done when:** a render run shows tracks and segments in the bucket and Liquidsoap playing from the local cache.

#### ENG-099 – Secrets management
- **Why not complete:** Vault integration is verified against a real Vault 2.1.2 in dev. **No production deployment reads from Vault**, and Icecast password rotation has not been done end-to-end in production.
- **How to implement:**
  1. Choose the production secret store: HashiCorp Vault (self-hosted or HCP), or the cloud's own (AWS Secrets Manager / GCP Secret Manager with External Secrets Operator on k8s).
  2. Load all secrets (Icecast source/admin/relay, LLM/TTS keys, DB, Redis, Sentry, paging, CAPTCHA) and remove them from `.env` on the server.
  3. Use Kubernetes auth (k8s) or AppRole (VM) with least-privilege policies. Turn on fail-closed in production.
  4. Run the rotation runbook for the Icecast source password: rotate in Vault → restart Liquidsoap and Icecast in order → check the stream comes back and listeners reconnect. Record how long it took.
- **What is needed:** a production Vault (HCP Vault ~USD 0.03+/hour, or self-hosted HA Vault) or a cloud secret manager; the production environment (ENG-141/142).
- **Done when:** production reads every secret from the vault; rotation drill recorded.

#### ENG-100 – Rate limiting, WAF, CAPTCHA
- **Why not complete:** rate limits, honeypot, optional Turnstile and an optional ModSecurity/CRS overlay all exist. Two AC gaps: **no load test of the limits**, and **CAPTCHA is optional, not required**.
- **How to implement:**
  1. Create a Cloudflare Turnstile site key (free), set it, and make CAPTCHA **required** on `POST /api/requests` and voice-note upload in production (`REQUIRE_CAPTCHA=1` style flag, reject without a token).
  2. Write a k6 or vegeta script against the request, listen-event and art endpoints. Check per-IP limits return 429 at the configured rate, legitimate traffic passes, and the WAF blocks SQLi/XSS under load.
  3. Optionally put the CDN's WAF (ENG-091) in front as the outer layer.
- **What is needed:** Turnstile key (free); a load-generation machine; public deployment for a realistic test.
- **Done when:** load test report shows the limits enforced; submission without CAPTCHA rejected in production config.

#### ENG-102 – Multi-persona / multi-station, personalisation, sponsorship
- **Why not complete:** multi-persona programs and capped sponsor reads exist. **Multi-station** (two stations at the same time) and **personalisation** do not. The labelling of sponsored reads should also be checked against the AC.
- **How to implement:**
  1. **Multi-station:** make station identity a config root (`STATION_ID`). Each station gets its own content dir (programs, clocks, personas), Liquidsoap instance + mount, orchestrator instance, and `station_id` column (or schema) in the DB. Compose: a second orchestrator + Liquidsoap pair with a different env file. API: route `/api/{station}/...` or a host-based station.
  2. **Personalisation:** start small with a per-listener station/stream choice and preferences stored client-side, or per-listener HLS with personalised ad/promo insertion later. Agree the scope with product first, because full per-listener programming changes the broadcast model.
  3. **Sponsorship labelling:** make sure every sponsor read starts or ends with a spoken "sponsored by" line, and that `play_log`/now-playing marks it `sponsored=true`. Add a test.
  4. Run two stations at once with different personas for a few hours.
- **What is needed:** product decision on personalisation scope; more CPU/RAM per extra station (roughly one orchestrator + Liquidsoap each); 1–2 weeks of engineering.
- **Done when:** two stations with different personas run concurrently; sponsored reads are labelled on air and in metadata.

#### ENG-104 – Self-hosted TTS/ASR/LLM option
- **Why not complete:** Piper, Ollama and faster-whisper adapters exist (Ollama ran). The AC needs commercial-use **licences verified**, and the plan expects a GPU node behind a queue. faster-whisper has not run, and no GPU node exists.
- **How to implement:**
  1. Provision 1 × 24 GB GPU node (cloud on-demand for testing).
  2. Run vLLM with a 7–14B instruct model whose licence permits commercial use (check Llama, Qwen and Gemma terms). Add an OpenAI-compatible vLLM adapter or point the Ollama adapter at it.
  3. Run faster-whisper on GPU with `tools/asr_bench.py`.
  4. For TTS, list every candidate's licence. Piper voices vary per voice, and XTTS (CPML) is non-commercial. Only enable those cleared.
  5. Put the GPU services behind the Arq queue and run the regression and latency suites against them.
  6. Record a licence table in `docs/decisions/`.
- **What is needed:** GPU node (about USD 300–1,200/month, or hourly for tests); legal review of model licences.
- **Done when:** self-hosted engines selectable through the same adapters and licence table approved.

#### ENG-105 – Cost levers and usage dashboards
- **Why not complete:** cache, voice tiers and TTS-character usage exist. The usage view has **no LLM token and no bandwidth figures** (the `usage_events` schema already allows `llm_tokens` and `bandwidth_mb`).
- **How to implement:**
  1. **LLM tokens:** in the LLM adapters (`rj_poc.AnthropicLLM`, Ollama), read the usage fields from the response (`usage.input_tokens` / `usage.output_tokens` for Anthropic; `prompt_eval_count` / `eval_count` for Ollama) and write a `usage_events` row of kind `llm_tokens` per call, with model and segment id. Cost = tokens × configured price per model.
  2. **Bandwidth:** poll Icecast stats (`total_bytes_sent` per mount) and the nginx/HLS access-log byte counts (or the CDN API) on the existing analytics poller, and record `bandwidth_mb` deltas.
  3. Add both to the usage API and the admin usage view, and add Grafana panels.
  4. Add tests for usage recording.
- **What is needed:** engineer time (1–2 days); CDN API access later for CDN bandwidth.
- **Done when:** usage view shows TTS characters, LLM tokens and bandwidth for a selectable period.

#### ENG-106 – Phase 5 exit: 5k listener load test
- **Why not complete:** `tools/load_test.py` is ready but has **not run at scale**. 5,000 listeners at 128 kbps is about 640 Mbps, which a laptop or single VM uplink cannot generate or serve.
- **How to implement:** see ENG-136, then sign the Phase 5 checklist.
- **What is needed:** ENG-136 complete.
- **Done when:** load test report at 5k concurrent attached to the signed checklist.

---

### Legal, Licensing and Ethics

#### ENG-110 – Music licensing
- **Why not complete:** only a checklist draft exists. **No licences are in place**, and the library is synthetic. This is the biggest business risk in the plan.
- **How to implement:**
  1. Close ENG-012 (route).
  2. With a media-law professional: apply for the needed licences (India: IPRS for composition, PPL for sound recordings, plus label agreements for streaming; other territories: SoundExchange/ASCAP/BMI/PRS). Or sign a royalty-free / commercial catalog agreement.
  3. Ingest the licensed catalog with a valid `license_ref` and expiry for every track. The selector refuses unlicensed or expired tracks.
  4. Set up any reporting the licences require (play logs per period exported from `play_log`). Add an export script if the format is specified.
- **What is needed:** legal advisor, licensing fees (vary widely), business owner time; weeks to months of lead time, so start now.
- **Done when:** licences or catalog terms on file; every active track has a valid `license_ref`; required play reports can be produced.

#### ENG-112 – Voice rights and consent records
- **Why not complete:** the code refuses custom voices without consent and stores consent records, but there are **no signed consent documents** and the voice source is not formally documented.
- **How to implement:**
  1. If using a stock synthetic voice (Azure/ElevenLabs library voice), document the vendor licence terms for commercial broadcast use in `docs/decisions/`. That is enough.
  2. If cloning or commissioning a voice: sign a written, scoped contract with the voice actor (usage, territory, duration, revocation, payment), store it securely, and register it in `content/consent.yaml` with a reference.
  3. Keep listener and caller consent records (already captured) and their retention under the privacy policy.
- **What is needed:** a decision on the voice (from ENG-013); a legal template for the voice contract; the voice actor if cloning.
- **Done when:** voice source documented; any cloned voice has a signed contract on file and referenced.

---

### Integration

#### ENG-123 – Failure-handling matrix integration
- **Why not complete:** every row was verified live **except** "Icecast down → CDN serves cached HLS segments", because there is no CDN.
- **How to implement:** after ENG-091, repeat the Icecast kill drill with listeners on the CDN HLS URL. Confirm playback continues (HLS comes from Liquidsoap → nginx, not Icecast) and record the recovery time. Add the result to the chaos report (ENG-134).
- **What is needed:** CDN (ENG-091).
- **Done when:** all seven rows of the matrix have a recorded live result.

#### ENG-124 – API ↔ frontends
- **Why not complete:** every screen was exercised in headless Chrome against `vite preview` + uvicorn, but **not clicked through on the nginx-served stack** (the real deployment path, with its proxying, caching, CSP and WAF). There is **no mobile app** (ENG-094).
- **How to implement:**
  1. Run the existing browser test suite (headless Chrome, 20 checks) against `http://<host>/` served by nginx in the compose stack, including the WAF overlay. Fix any CSP, proxy or SSE buffering issues (SSE through nginx needs `proxy_buffering off`).
  2. Add the mobile app checks after ENG-094.
- **What is needed:** compose stack running (exists); ENG-094 for the mobile part.
- **Done when:** all screens pass on the nginx-served stack; mobile app tested against the deployed API.

---

### Testing & Validation

#### ENG-131 – Prompt regression suite (200 contexts)
- **Why not complete:** 200 contexts pass with the offline writers, and tone scoring exists. With a **real LLM**, only Ollama ran (4 of 20 passed). The AC is about the real LLM: all 200 contexts must pass the automated checks.
- **How to implement:**
  1. With the hosted model from ENG-014: `RUN_LLM_REGRESSION=1 pytest tests/test_prompt_regression.py` over all 200 contexts.
  2. For failures, decide whether the prompt, the context, or the check is wrong, and fix it. Re-run until 200/200 pass.
  3. Run `tools/tone_score.py` with an LLM-as-judge and append to `RJ_TONE_HISTORY` so tone is tracked over time.
  4. Add a nightly or pre-release CI job (with a cost cap) that runs the suite against the production model.
- **What is needed:** hosted LLM API credit (a full run is a few hundred calls, a few USD); CI secret for the key.
- **Done when:** 200/200 pass with the production model; tone history has entries over time.

#### ENG-135 – Soak test (72 hours)
- **Why not complete:** the harness is ready but has **not run**. It needs 72 h of wall-clock time on a stable host.
- **How to implement:** like ENG-049 but 72 h. Also sample memory (RSS) per container every 5 min, disk usage of media/segments/logs/WAL, Postgres size, LUFS drift, and Liquidsoap clock drift. Afterwards, check for upward trends (leaks) and confirm the janitor and log rotation keep disk flat. Write `docs/reports/soak_72h_<date>.md`.
- **What is needed:** always-on VM for 3+ days (plus the off-host probe); LLM/TTS credit for about 3,000–4,000 segments; an engineer to set it up and review.
- **Done when:** report shows no leaks, drift or disk exhaustion and zero dead air.

#### ENG-136 – Load test (1k–5k listeners)
- **Why not complete:** `tools/load_test.py` is tested locally but **not at scale**. Generating 1k–5k streams needs distributed load generators, and the server side needs enough bandwidth (5k × 128 kbps ≈ 640 Mbps).
- **How to implement:**
  1. Deploy the production-like setup: Icecast relays and/or CDN for HLS (ENG-091).
  2. Run the load from several cloud machines (k6 distributed, or several `load_test.py` workers) in steps: 500 → 1k → 2.5k → 5k, holding each step 10–15 min. Test the Icecast MP3 mount and HLS separately.
  3. Measure: connect success, time to first byte, stalls/rebuffers per listener, server CPU/network, and that the on-air stream does not degrade (external probe stays green).
  4. Tune Icecast `<clients>`, sources and relays, worker connections, and CDN caching as needed.
- **What is needed:** several load-generator VMs for a few hours; CDN; bandwidth budget (a 1-hour 5k test is roughly 290 GB of egress at 128 kbps); a CDN that permits load testing (tell the provider first).
- **Done when:** report shows target concurrency held without stream degradation.

#### ENG-137 – Weekly human listening panel
- **Why not complete:** tool and CSV template exist, but **no panel has been held**. It needs people and recurring weekly sessions.
- **How to implement:**
  1. Recruit 10 listeners from the target audience, including native speakers of the Indic language(s), and keep the same people where possible.
  2. Every week, pick 10–15 minutes of recent air (random segments across dayparts) and have them rate naturalness, repetitiveness and annoyance (1–5) with `tools/listening_panel.py`.
  3. Store results and plot the trend. Act on low scores (prosody, lexicon, persona edits).
- **What is needed:** 10 listeners (~30 min/week each, possibly paid); a coordinator; ENG-049 running so there is real air to sample.
- **Done when:** at least the first few weekly scores are recorded and naturalness is tracked against ≥ 4/5.

---

### Deployment / Release

#### ENG-140 – Docker Compose MVP (single VM)
- **Why not complete:** the core stack starts cleanly with stream on 8000, API on 8080 and web on 80. Gaps: (1) the AC counts **nine services** including Prometheus and Grafana, but the clean run started 7 core services; Grafana/Loki/backup profiles were not started. (2) Every `./airj start` **recreates** icecast/api/orchestrator/web, which drops listeners.
- **How to implement:**
  1. Run `./airj start` with the `ops` profile (Prometheus + Grafana, plus `logs` if wanted) and check all nine plan services report healthy. Add healthchecks to Prometheus and Grafana if missing.
  2. Find out why the containers are recreated. Usually it is a changing env value, a rebuilt image tag, or a config hash in labels. Make `./airj start` idempotent: `docker compose up -d` without `--force-recreate`, stable image tags, and config changes only when files change. Check that a second `./airj start` reports "up-to-date" for every service.
  3. Run the stack on the target VM (ENG-141).
- **What is needed:** engineer time (about 1 day); the VM for the final check.
- **Done when:** nine services healthy from one command; a repeated start does not restart running services.

#### ENG-141 – VM provisioning
- **Why not complete:** `scripts/provision_vm.sh` and `ops/cloud-init.yaml` exist, but **they have not run on a VM**.
- **How to implement:**
  1. Create a VM: 4 vCPU / 8 GB RAM / 100+ GB SSD, Ubuntu LTS, in a region near listeners (for example Mumbai/Chennai for an Indian audience).
  2. Boot it with `ops/cloud-init.yaml` (or run `provision_vm.sh`). Set up the firewall (only 80/443 public, plus 8000 if Icecast is direct), DNS + TLS (Let's Encrypt), and the Docker log driver with limits.
  3. Start the stack and check resource use stays within limits under normal operation (CPU, RAM, disk growth per day).
  4. Write down the steps actually taken in `DEPLOYMENT.md`.
- **What is needed:** cloud account and budget (about USD 60–200/month per Appendix A); a domain name; DNS access.
- **Done when:** VM provisioned to spec, stack running, resource figures recorded.

#### ENG-142 – Kubernetes deployment
- **Why not complete:** 17 manifests pass strict validation but **have not been applied to a cluster**. The AC needs a live cluster with probes, shared storage and restricted internal ports.
- **How to implement:**
  1. Create a cluster (managed EKS/GKE/AKS, or k3s on 2–3 VMs for a start). Install an ingress controller, cert-manager, and a storage class that supports **ReadWriteMany** for the shared media volume (EFS/Filestore/Azure Files/NFS/Longhorn).
  2. `kubectl apply -k k8s/` to a staging namespace. Load secrets through Vault or External Secrets (ENG-099).
  3. Check: all pods Ready; liveness and readiness probes work (kill a pod → it restarts); orchestrator and Liquidsoap see the same media; NetworkPolicies block internal ports (telnet 1234, harbor, Postgres, Redis) from outside.
  4. Repeat the kill drills and HA failover from the compose verification on the cluster.
  5. Drill the k8s backup and PITR side (open note in ENG-101).
- **What is needed:** a k8s cluster (about USD 100–300/month managed, less with k3s); RWX storage; an engineer with k8s experience (about 1 week).
- **Done when:** station runs on the live cluster, probes and drills pass, and internal ports are restricted.

---

### Final End-to-End Validation

#### ENG-150 – Success metrics validation
- **Why not complete:** only the template exists. The AC needs **a full week of operation** with all targets met. That needs a public station with real listeners, and ENG-015 targets signed off.
- **How to implement:**
  1. Close ENG-015 (targets) and run publicly with real listeners (needs ENG-049, 141, 074).
  2. For one week, collect: dead-air minutes (external probe), average listening time (`listen_sessions` analytics), naturalness (weekly panel ENG-137), moderation-fail-after-air (after-air flags from ENG-076).
  3. Fill `metrics-validation-template.md` with the numbers and sources.
- **What is needed:** a public running station, listeners, the panel, one week.
- **Done when:** completed template shows all four targets met for a full week.

#### ENG-151 – Phase exit sign-off and risk review
- **Why not complete:** checklists and the risk table are drafted. Nobody has signed off, and the phase exits it depends on (ENG-016, 049, 068, 076, 089, 106) are not met.
- **How to implement:** after each phase exit is met, hold a review with the tech lead, product owner and legal advisor. Go through every phase checklist and every risk row in the traceability table with evidence links (reports, ADRs, licences). Record signatures and dates.
- **What is needed:** all phase exits complete; stakeholder time.
- **Done when:** a signed checklist covering every phase and every risk.

---

## 3. Recommended order of work

| Step | Work | Unblocks | Owner |
|---|---|---|---|
| 1 | **Now, engineering only:** commit and verify the uncommitted work (ENG-061 A/B personas, ENG-066 loudness, ENG-063 call stats, Alertmanager renderer); ENG-098 segment publish (needs approval for the `station.py` edit); ENG-105 tokens + bandwidth; ENG-140 nine services + idempotent start; ENG-091 discontinuity fix | 6–7 tasks to Completed with no outside dependency | Backend + audio engineer |
| 2 | **Decisions:** language/name (ENG-011), music route (ENG-012), success metrics (ENG-015); start licensing (ENG-110) | Phase 0, licensing lead time | Client / product owner / legal |
| 3 | **Accounts and budget:** hosted LLM key, TTS keys, cloud VM, domain + TLS, Sentry, paging tool, CDN, Turnstile | ENG-013/014/049/063/064/065/082/091/100/131/141 | Tech lead / finance |
| 4 | **Evaluations:** TTS bake-off with panel (ENG-013), LLM eval + real regression (ENG-014, 131), persona approval (ENG-010), demo clip (ENG-016) | Phase 0 exit | Engineers + panel + client |
| 5 | **Deploy and run:** VM (ENG-141), off-host probe (ENG-065), alert drills (ENG-064), 24 h run (ENG-049), 72 h soak (ENG-135 → 068) | Phase 1 and 2 exits | Ops / on-call |
| 6 | **Interaction and live:** ASR (ENG-073/081), LiveKit (ENG-080), fast LLM streaming (ENG-082), SIP (ENG-086), latency validation (ENG-089), pilot listeners (ENG-076) | Phase 3 and 4 exits | Backend + realtime engineer |
| 7 | **Scale:** CDN (ENG-091/123), HE-AAC (ENG-090), mobile web + apps (ENG-092/094/124), k8s (ENG-142), Vault (ENG-099), load test (ENG-136 → 106), directories (ENG-095), multi-station (ENG-102), GPU self-hosting (ENG-104) | Phase 5 exit | Full team |
| 8 | **Final:** one-week metrics validation (ENG-150), sign-off (ENG-151) | Project closure | All stakeholders |

## 4. Consolidated list of what is needed

**People**
- Client/product owner for decisions and sign-offs (ENG-010, 011, 012, 015, 016, 076, 150, 151)
- Media-law advisor (ENG-012, 110, 112, 113 review)
- 10+ listeners for the bake-off and the weekly panel (ENG-013, 014, 137)
- Moderator for requests during the pilot (ENG-076)
- On-call owner (ENG-064)
- Mobile developer (ENG-094)
- Engineer with k8s experience (ENG-142)

**Accounts / services**
- Hosted LLM API (ENG-014, 082, 089, 131)
- TTS vendor keys for the bake-off and production (ENG-013)
- ASR vendor or GPU (ENG-073, 081)
- LiveKit (ENG-080)
- SIP/telephony provider + number (ENG-086)
- Sentry (ENG-063)
- Paging tool (ENG-064)
- CDN (ENG-091, 123, 136)
- Cloudflare Turnstile (ENG-100)
- Vault or cloud secret manager (ENG-099)
- Apple and Google developer accounts (ENG-094)
- Device cloud or test phones (ENG-090, 092, 094)

**Infrastructure**
- Production VM 4 vCPU / 8 GB / 100 GB SSD (ENG-141)
- Second off-host machine or cron service for the probe (ENG-065)
- Domain + HTTPS (ENG-091, 092, 095)
- k8s cluster with RWX storage (ENG-142)
- MinIO/S3 bucket (ENG-098)
- 24 GB GPU node (ENG-104, optionally 081/082)
- Load-generator VMs (ENG-136)

**Content / legal artefacts**
- Licensed or royalty-free music catalog with `license_ref` (ENG-012, 110)
- Signed voice contract if cloning (ENG-112)
- Approved persona bible (ENG-010)
- Accepted ADRs (ENG-011, 012, ADR-0003)
- Signed phase checklists (ENG-076, 151)

**Time**
- 24 h run (ENG-049)
- 72 h soak (ENG-135)
- 1–2 week pilot (ENG-076)
- One measured week (ENG-150)
- Weekly panels (ENG-137)
- Licensing lead time: weeks to months, so start first
