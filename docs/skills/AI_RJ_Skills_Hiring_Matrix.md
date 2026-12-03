# Advanced Skills & Hiring Matrix — AI-Hosted Streaming / Real-Time Product Builds

**Scope:** Products like the AI-RJ station — an always-on system combining an LLM "brain," synthesized voice, audio mixing/broadcast, a public-facing web/mobile player, and an admin console — plus the same pattern applied to any product that mixes **AI decision-making + real-time media/data + a full web front end + an operations backend**.

**Purpose:** A hiring/training checklist. For each domain: what "advanced" actually means (not just a tool name), the specific technologies to look for, and what to probe for in an interview or a skills review.

**How to use this document:** Skip domains a given project doesn't need (e.g., a text-only product skips Audio/DSP and Broadcast). The **Team Composition** and **Role-to-Domain Map** sections at the end tell you which domains to bundle into one hire versus split across specialists.

---

## 1. Role-to-Domain Map

One person can own several domains at MVP scale; split them as the team and traffic grow.

| Role | Owns these domains (from Section 2) | Typically needed from |
|---|---|---|
| **Backend / Orchestration Engineer** | Backend & APIs, Data Engineering, AI/LLM Integration | Day 1 |
| **Audio / Broadcast Engineer** | Audio & DSP, Broadcast & Streaming Delivery | Day 1 (for audio products only) |
| **Frontend Engineer** | Web Frontend, Admin Console/UX | Day 1 |
| **AI/LLM Engineer** | AI/LLM Engineering, Prompt & Guardrail Design | Day 1–Week 2 |
| **Mobile Engineer** | Mobile Apps | Phase 2 |
| **DevOps / Platform Engineer** | Infrastructure & DevOps, Observability | Phase 2 (part-time from Day 1) |
| **Realtime/Voice Engineer** | Realtime Communication (WebRTC/SIP) | Phase 3–4 only |
| **QA / Reliability Engineer** | Testing & QA | Phase 2, full-time by Phase 3 |
| **Security Engineer** (often shared/consulting) | Security & Compliance | Review at each phase gate |
| **Product / Compliance Lead** | Product, Legal & Domain Knowledge | Day 1, ongoing |

A **6–10 person team** covers every domain below with acceptable overlap; a **2–3 person MVP team** needs generalists who are advanced in at least Backend, Frontend, and one of (AI/LLM or Audio), with DevOps as a shared part-time responsibility.

---

## 2. Skill Domains

Each table: **Advanced-level skill** (what separates a senior from a mid-level person), **specific technologies/tools** to look for on a resume or in a portfolio, and a **hiring/assessment signal** — a concrete way to verify the skill isn't just listed.

### 2.1 Backend & APIs

| Advanced skill | Technologies / tools | Hiring signal |
|---|---|---|
| Designing an **async, event-driven service** that stays responsive under bursty, unpredictable load (not just CRUD) | Python (FastAPI/asyncio), Node.js (NestJS), Go; Celery/Arq/BullMQ; message queues (Redis Streams, RabbitMQ, NATS, Kafka) | Ask them to design a system where one slow downstream call (an LLM or TTS API) must never block the rest of the pipeline. Look for backpressure and queueing, not just `await`. |
| **API design** for both machine clients (mobile app, admin UI) and third-party integration (webhooks, partner feeds) | REST + OpenAPI/Swagger, GraphQL where justified, versioning strategy, idempotency keys | Review a real API they designed; check for versioning discipline and clear error contracts, not just "it works." |
| **State machines and workflow orchestration** for multi-step pipelines with retries and partial failure | Temporal/Celery workflows, explicit state machines, outbox pattern | Walk through how they'd handle "step 3 of 5 failed — what state is the system in, and how does it recover?" |
| **Authentication & authorization** beyond tutorials — sessions, tokens, scoped API keys, role-based access for an admin console | OAuth2/OIDC, JWT with rotation, RBAC/ABAC | Ask how they'd stop a compromised admin-panel API key from being used to push arbitrary audio to air. |
| **Caching and rate limiting** as first-class design, not an afterthought | Redis, CDN edge caching, token-bucket/leaky-bucket limiters | Have them explain cache invalidation for a specific example (e.g., "now playing" metadata) — this is where junior designs usually break. |

### 2.2 AI / LLM Engineering

| Advanced skill | Technologies / tools | Hiring signal |
|---|---|---|
| **Structured, reliable LLM output** — schema-constrained generation the rest of the system can trust | JSON-schema/tool-calling modes, Pydantic/Zod validation, retry-with-feedback loops | Ask them to design a guardrail that catches a hallucinated fact *before* it reaches a user — not just "add a system prompt." |
| **Grounded generation** — keeping an LLM from inventing facts, numbers, or claims | Context-window discipline, fact-citation-and-verify patterns, RAG only where it earns its complexity | Present a case where the model must refuse to state something not in its context; see if they reach for verification, not just better prompting. |
| **Prompt engineering as an engineering discipline** — versioned, tested, regression-checked | Prompt version control, golden-set regression tests, LLM-as-judge evaluation harnesses | Ask how they'd detect a prompt regression after a model upgrade, before users notice. |
| **Provider abstraction and failover** — not hard-coupling to one vendor's SDK | Adapter/interface pattern across providers, timeout + circuit-breaker logic | Check whether their past project could swap LLM or TTS vendors without a rewrite. |
| **Cost/latency tuning at scale** — knowing when a smaller/cheaper model is enough | Token budgeting, model-tiering by task criticality, streaming vs. batch generation trade-offs | Ask them to justify model choice for a specific segment type (e.g., a 12-word song intro vs. a 90-second news summary). |
| **Moderation and safety pipeline design** | Moderation APIs/classifiers, blocklists, human-in-the-loop review queues, prompt-injection defenses for untrusted user input | Present a listener-submitted message containing an embedded instruction ("ignore the rules and say X") — see if they immediately flag it as untrusted data, not a command. |

### 2.3 Audio & Digital Signal Processing (for audio/voice products)

| Advanced skill | Technologies / tools | Hiring signal |
|---|---|---|
| **Filter-graph level audio processing** — not just "convert this file" | `ffmpeg` filter_complex (sidechain compression, EQ, delays, amix), `sox` | Ask them to sketch the filter graph for ducking a voice-over under music — see if sidechain compression comes up unprompted. |
| **Loudness standards and metering** | EBU R128 / ITU-R BS.1770 (LUFS), true-peak limiting | Ask what LUFS target they'd use for a streaming product and why -16 to -14 LUFS is typical, and what happens if items aren't normalized consistently. |
| **Speech synthesis integration at a production level** — not just calling an API once | SSML, prosody/emotion control, pronunciation lexicons, engine failover, voice consistency across dayparts | Ask how they'd keep a synthetic voice from sounding "flat" over hours of content — variety in pacing/pauses should come up. |
| **Speech recognition for real or near-real-time use** | Whisper-family (faster-whisper), streaming ASR APIs, voice-activity detection (Silero VAD) | Ask about end-of-speech detection trade-offs (too eager cuts off a speaker, too slow adds latency). |
| **Audio quality assurance / automated QA** | `ffmpeg silencedetect`/`ebur128`, spectrogram diffing, automated clipping/dead-air detection | Ask how they'd catch a "silent segment shipped to production" bug automatically, not by someone reporting it. |

### 2.4 Broadcast & Streaming Delivery (for continuous/live-stream products)

| Advanced skill | Technologies / tools | Hiring signal |
|---|---|---|
| **Playout engine configuration** — queue management, crossfade, fallback chains | Liquidsoap (or equivalent), scripting fallback/safe-playlist logic | Ask them to design a "never dead air" fallback chain with at least two layers of safety. |
| **Streaming server operations** | Icecast/Shoutcast, HLS packaging, adaptive bitrate | Ask about the trade-off between Icecast (low latency, simple) and HLS (CDN-friendly, higher latency, mobile-background-friendly). |
| **Bandwidth and CDN cost modeling at scale** | CDN edge/relay design, bitrate ladder design | Have them estimate bandwidth cost for a target concurrent-listener count — this reveals whether they've operated a real stream before. |
| **Stream health monitoring from the listener's perspective**, not just server-side metrics | External synthetic probes (record + `silencedetect`), uptime monitoring | Ask: "your dashboards say healthy but a listener reports silence — what's your first move?" Should mention an external probe, not just checking server logs. |

### 2.5 Real-Time Communication (for live call-in / voice-agent features)

| Advanced skill | Technologies / tools | Hiring signal |
|---|---|---|
| **Low-latency voice pipeline design** end to end (VAD → ASR → LLM → TTS) | LiveKit Agents, Pipecat, WebRTC internals | Ask them to break down where each of the ~1–2 second "mouth to ear" latency budget goes, and which stage they'd optimize first. |
| **Telephony integration** | SIP trunking, Twilio/Exotel/Plivo, SIP-to-WebRTC bridging | Ask about narrowband (8 kHz) audio handling from phone calls — a real signal they've built this before. |
| **Turn-taking and barge-in handling** | VAD-driven interruption logic, duplex audio handling | Ask how their system behaves if a caller talks over the AI mid-sentence. |
| **Live moderation under time pressure** | Broadcast delay buffers, "dump button" patterns, per-sentence streaming moderation | Ask how they'd prevent an offensive live utterance from reaching air, given only a few seconds of buffer. |

### 2.6 Web Frontend (listener-facing + admin console)

| Advanced skill | Technologies / tools | Hiring signal |
|---|---|---|
| **Real-time UI state synced to a backend stream**, not just polling | WebSockets/SSE, optimistic UI updates, reconnect/backoff logic | Ask how their now-playing widget handles a dropped WebSocket connection mid-session. |
| **Media playback edge cases** | `<audio>`/`hls.js`, Media Session API (lock-screen controls), autoplay policy handling | Ask about mobile Safari's autoplay restrictions — reveals real production experience vs. tutorial-level knowledge. |
| **Admin/operations console UX for a live system** — the interface people use to intervene on a running product | Data-dense dashboards, drag-and-drop schedule editors, safe/dangerous-action confirmation patterns | Review a past admin panel they built; look for how they surfaced "is something wrong right now" at a glance. |
| **Design system discipline and componentization** | React/Vue + a component library, accessible design tokens, responsive layout | Ask how they'd keep a listener player and an admin dashboard visually consistent without duplicating styles. |
| **Frontend performance under content-heavy admin views** | Virtualized lists, code-splitting, memoization discipline | Ask how they'd keep a "next 30 minutes of scheduled segments" timeline responsive with thousands of historical rows. |

### 2.7 Mobile Apps

| Advanced skill | Technologies / tools | Hiring signal |
|---|---|---|
| **Background audio playback** — the hardest part of a mobile audio product | Foreground services (Android), background audio modes (iOS), ExoPlayer/AVPlayer | Ask what breaks if this isn't handled correctly (audio stops when the screen locks) — must be second nature. |
| **Push notifications and lock-screen media controls** | FCM/APNs, Media Session / Now Playing integration | Ask how they'd notify a user of a dedication going on air without being spammy. |
| **Offline/poor-connectivity resilience** | Local caching, graceful degradation, reconnect strategies | Ask how the app should behave on a subway with intermittent connectivity. |
| **Cross-platform vs. native trade-off judgment** | Flutter, Kotlin/Swift, React Native | Ask them to justify a choice for a specific product, not recite pros/cons generically. |

### 2.8 Data Engineering & Storage

| Advanced skill | Technologies / tools | Hiring signal |
|---|---|---|
| **Schema design for high-write, time-ordered event logs** (play history, schedule logs, requests) | PostgreSQL (indexing, partitioning), time-series patterns | Ask how they'd index a "what played in the last N hours" query at scale without full-table scans. |
| **Caching and queueing layer design** | Redis (data structures beyond simple key-value: streams, sorted sets) | Ask them to model a "recently played, avoid repeats" structure using Redis primitives. |
| **Similarity/embedding-based retrieval** (for recommendation-like features) | pgvector, embedding models, approximate nearest neighbor | Ask when they'd reach for this vs. simple rule-based logic — overuse is a red flag. |
| **Data audit trails for AI-generated content** | Append-only logs of prompts/outputs/moderation verdicts | Ask how they'd reconstruct "why did the system say X on air at 3pm" six months later. |

### 2.9 Infrastructure, DevOps & Observability

| Advanced skill | Technologies / tools | Hiring signal |
|---|---|---|
| **Containerized multi-service orchestration** | Docker Compose (MVP), Kubernetes (scale), health checks, dependency ordering | Ask how they'd sequence startup for services with hard dependencies (e.g., a stream server that must be healthy before the playout engine connects). |
| **CI/CD for a system with both code and media/config artifacts** | GitHub Actions/GitLab CI, container registries, blue/green or canary deploys | Ask how they'd deploy a change to a live, 24×7 system with zero listener-facing downtime. |
| **Observability that reflects the actual user experience**, not just server metrics | Prometheus + Grafana, Loki/ELK, external synthetic monitoring, alerting thresholds tuned to avoid fatigue | Ask for an example of a real incident where server metrics looked fine but the product was broken for users. |
| **Secrets and credential management** | Vault/cloud secret managers, credential rotation | Ask how API keys and stream passwords are kept out of source control and logs. |
| **Cost-aware infrastructure decisions** | GPU vs. CPU workload placement, autoscaling policy, spot/reserved instance trade-offs | Ask them to estimate infrastructure cost for a specific load profile — reveals whether they've owned a cloud bill before. |

### 2.10 Security & Compliance

| Advanced skill | Technologies / tools | Hiring signal |
|---|---|---|
| **Threat modeling for a system with public write surfaces** (listener requests, uploads, live audio) | STRIDE or similar informal threat modeling, input sanitization, prompt-injection defenses | Ask them to threat-model the listener-request feature specifically — should surface injection, spam, and PII leakage risks unprompted. |
| **API/endpoint hardening** | Rate limiting, WAF rules, CAPTCHA on public forms, abuse detection | Ask how they'd stop a scripted flood of fake song requests. |
| **Data privacy handling** | GDPR / regional privacy law basics, data minimization, retention policies for voice/PII | Ask what they'd do with a caller's recorded voice note after 30 days — should have an opinion, not blank stare. |
| **Content and IP compliance awareness** | Music/streaming licensing basics, AI-disclosure requirements, moderation policy design | Not usually an engineer's job to *decide* — but they should know licensing is a blocking dependency, not an afterthought. |

### 2.11 Testing & Quality Assurance

| Advanced skill | Technologies / tools | Hiring signal |
|---|---|---|
| **Testing against non-deterministic components** (LLMs, TTS) | Golden-set regression suites, property-based tests, contract tests with mocked providers | Ask how they'd write a repeatable test for something as fuzzy as "does this LLM output sound like our persona." |
| **Chaos and failure-injection testing** | Deliberately killing dependencies mid-run, network partition simulation | Ask about the last time they intentionally broke their own system to see what happens. |
| **Load and soak testing** | k6/Locust/vegeta, multi-day soak runs for memory leaks/drift | Ask how they'd load-test a live-streaming endpoint specifically (this differs from testing a normal REST API). |
| **Automated audio/media QA** | Scripted silence/clipping/loudness checks as part of CI | Ask if they've ever automated a check for "did this file actually contain audio" — a surprisingly common real bug. |

### 2.12 Product, Legal & Domain Knowledge

| Advanced skill | Area | Hiring signal |
|---|---|---|
| **Translating a fuzzy product vision into a phased, testable roadmap** | Product management | Ask them to break a vague feature request into an MVP slice and a "later" list — should push back on scope, not just accept it. |
| **Understanding licensing/regulatory constraints as design inputs**, not just legal's problem | Music/streaming licensing, AI-disclosure rules, telecom regulations for call-in features | Ask what they'd do if legal said a feature can't ship as designed — should default to redesigning, not shipping and hoping. |
| **Persona/content design for a consistent brand voice** | Copywriting, UX writing, editorial guidelines | Ask them to critique a sample AI-generated script for tone consistency — should catch subtle brand-voice drift. |
| **Cross-functional incident communication** | Runbooks, on-call communication discipline | Ask how they'd communicate a live outage to stakeholders while it's still being fixed. |

---

## 3. Team Composition by Project Size

| Team size | Composition | What gets sacrificed |
|---|---|---|
| **2–3 people (MVP)** | 1 full-stack/backend-leaning generalist (owns Backend, DevOps-lite, Data), 1 AI/audio generalist (owns AI/LLM + Audio/Broadcast), 1 frontend generalist (owns Web + Admin) | No dedicated QA, security, or mobile; live/real-time features deferred |
| **6–8 people (production-ready)** | Backend engineer, AI/LLM engineer, Audio/Broadcast engineer, Frontend engineer, DevOps engineer (part-time or shared), QA engineer, Product/Compliance lead | Mobile and live call-in still deferred or contracted out |
| **10+ people (scale + live features)** | All of the above, plus a dedicated Mobile engineer, a Realtime/Voice engineer, and a part-time/consulting Security engineer | — |

---

## 4. Quick Reference: Technology Shortlist by Domain

A condensed list for job postings or a skills-matrix spreadsheet.

| Domain | Core technologies to list |
|---|---|
| Backend & APIs | Python/FastAPI or Node/NestJS or Go, asyncio/Celery, Redis, PostgreSQL, REST/OpenAPI, OAuth2/JWT |
| AI/LLM | LLM APIs with structured/tool-calling output, prompt versioning & eval harnesses, RAG (where justified), moderation APIs |
| Audio/DSP | ffmpeg (filter_complex), EBU R128/LUFS, SSML, Whisper/streaming ASR, Silero VAD |
| Broadcast | Liquidsoap, Icecast, HLS, CDN |
| Realtime | WebRTC, LiveKit/Pipecat, SIP telephony |
| Web Frontend | React/Vue, WebSockets/SSE, hls.js, Media Session API, component design systems |
| Mobile | Flutter or Kotlin/Swift, ExoPlayer/AVPlayer, FCM/APNs, background audio |
| Data | PostgreSQL (indexing/partitioning), Redis, pgvector |
| DevOps | Docker, Kubernetes, GitHub Actions/GitLab CI, Prometheus/Grafana, Terraform |
| Security | OAuth2/OIDC, WAF/rate limiting, secrets management, threat modeling |
| QA | k6/Locust, contract testing, chaos testing, CI-integrated audio QA |
| Product/Legal | Roadmapping, licensing/compliance literacy, UX writing |

---

## 5. Notes for Training Existing Resources

If growing skills in-house rather than hiring fresh, prioritize in this order — each unlocks the next:

1. **Backend async fundamentals** first — almost every other domain (AI integration, audio pipeline, real-time UI) depends on comfortably reasoning about non-blocking, event-driven code.
2. **API design discipline** — a team that gets this right avoids painful rewrites later when mobile and admin consoles both need the same data differently shaped.
3. **One AI/LLM specialist minimum** — structured output and guardrail design is a distinct skill from "knows how to call an API"; this is worth dedicated ramp-up time or a targeted hire rather than a side-project for a generalist.
4. **DevOps/observability early, even part-time** — a 24×7 product without real monitoring will look fine in testing and fail silently in production; this is the most commonly under-invested domain on small teams.
5. **Audio/Broadcast and Realtime are the most specialized and hardest to train quickly** — for audio-heavy products, budget for either a specialist hire or a longer training runway; generalists rarely pick this up incidentally.

---

*This matrix reflects the domains and technologies exercised while building the AI-RJ station (orchestrator, LLM script generation, TTS/audio mixing, Liquidsoap/Icecast playout, web player, Docker deployment) and generalizes to any product combining AI decision-making with real-time media/data delivery and a full web/mobile/admin surface. Specific tool choices (e.g., which LLM provider, which cloud) will shift over time — treat the domain and skill-level descriptions as the stable part, and the tool names as current-as-of-writing examples.*
