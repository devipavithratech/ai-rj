# Advanced Skills & Hiring Matrix — AI Model / Agentic Product Development

**Scope:** Any product where an **AI model or agentic system makes decisions or takes actions** as a core part of the product — not just a chatbot bolted onto a UI. Covers the AI/agent core plus everything it takes to ship that as a real product: backend, data, frontend, mobile, admin tooling, infra, security, QA, and the domain-specific layers such products usually plug into (IoT/hardware, business systems like ERP/CRM, real-time media).

**Purpose:** A hiring/training checklist. For each domain: what "advanced" actually means (not just a tool name on a resume), the specific technologies to look for, and a concrete way to probe for the skill in an interview.

**How to use this document:**
- Sections 2.1–2.13 are the **core domains** most AI/agentic products need.
- Section 3 is a set of **optional add-on modules** — pull in only the ones relevant to the specific product (e.g., an IoT dashboard needs the Hardware/IoT module; a radio-style or voice product needs Audio/Broadcast; a customer-facing autonomous assistant needs Real-Time Voice).
- Sections 4–6 turn all of this into role definitions, team sizing, and a quick-reference list.
- Section 7 is a **standalone, reusable worksheet** — fill it in once per new agentic feature to decide how much autonomy it starts with and what has to be true before it earns more.

---

## 1. Role-to-Domain Map

| Role | Owns these domains | Typically needed from |
|---|---|---|
| **AI/Agent Engineer** | AI/LLM Core, Agentic Systems & Orchestration, Evaluation | Day 1 |
| **Backend / Platform Engineer** | Backend & APIs, Data Engineering | Day 1 |
| **MLOps / AI Infra Engineer** | Model Serving & AI Infra, Observability | Phase 2 (part-time from Day 1) |
| **Frontend Engineer** | Web Frontend, Admin/Ops Console | Day 1 |
| **Mobile Engineer** | Mobile Apps | Phase 2+ |
| **DevOps Engineer** | Infrastructure & Deployment | Part-time from Day 1, full-time Phase 2 |
| **AI Security Engineer** (often shared/consulting) | AI Safety & Security | Review at every phase gate; hands-on before any autonomous action ships |
| **QA / Eval Engineer** | Testing & Evaluation | Phase 2, full-time by Phase 3 |
| **Domain Integration Engineer** | Whichever Section 3 module(s) apply | As soon as the domain is chosen |
| **Product / Compliance Lead** | Product, Governance & Domain Knowledge | Day 1, ongoing |

A small team (2–4 people) needs generalists who are advanced in **AI/LLM Core + Agentic Systems**, **Backend & Data**, and **Frontend**, with AI Safety and Evaluation treated as a checklist everyone owns rather than a dedicated hire.

---

## 2. Core Domains

### 2.1 AI / LLM Core Engineering

| Advanced skill | Technologies / tools | Hiring signal |
|---|---|---|
| **Structured, schema-constrained output** the rest of the system can trust without parsing free text | JSON-schema/tool-calling modes, Pydantic/Zod validation, retry-with-feedback loops | Ask them to design a guardrail that catches malformed or hallucinated output *before* it reaches a downstream action — not just "improve the prompt." |
| **Grounded generation** — keeping the model from inventing facts, numbers, or claims it wasn't given | Context-window discipline, retrieval-augmented generation (RAG) only where it earns its complexity, citation-and-verify patterns | Present a case where the model must refuse to state something outside its provided context; see if they reach for verification, not just a stronger prompt. |
| **Prompt engineering as an engineering discipline** — versioned, tested, regression-checked, not tribal knowledge in one person's head | Prompt version control, golden-set regression tests, LLM-as-judge evaluation harnesses | Ask how they'd detect a prompt or model-upgrade regression before users notice it. |
| **Provider and model abstraction** — not hard-coupling business logic to one vendor's SDK or one model's quirks | Adapter/interface pattern across providers, timeout + circuit-breaker logic, fallback model tiers | Check whether a past project could swap the underlying model or provider without a rewrite. |
| **Cost/latency tuning at scale** — knowing when a smaller/cheaper/faster model is enough for a given step | Token budgeting, task-based model tiering, streaming vs. batch generation trade-offs | Ask them to justify model choice for two different steps in the same pipeline (e.g., a classification step vs. a creative-writing step). |
| **Context management for long-running interactions** | Summarization/compaction strategies, sliding windows, relevance-based context pruning | Ask how they'd keep a long-running agent from either losing important early context or blowing the context budget. |

### 2.2 Agentic Systems & Orchestration

This is the domain that separates "calls an LLM API" from "builds an agent that plans, acts, and adapts." Treat it as a distinct hire or a dedicated deep-dive, not something a generalist picks up incidentally.

| Advanced skill | Technologies / tools | Hiring signal |
|---|---|---|
| **Agent architecture selection** — matching the pattern to the problem instead of defaulting to one | Single-agent tool-use loops, ReAct-style reasoning, plan-and-execute, supervisor/worker multi-agent patterns | Ask them to justify why a task needs (or doesn't need) multiple agents — a lot of real-world tasks don't, and knowing that is itself a signal of seniority. |
| **Tool/function design for agent use** — tools that are unambiguous and hard to misuse, not just "an API wrapped in a description" | Tool schemas with tight input contracts, tool registries, least-privilege tool scoping | Review a tool definition they wrote; check if it prevents an ambiguous call (e.g., a "delete" tool that can't be invoked without an explicit confirmation parameter). |
| **Multi-agent coordination** — state sharing, handoffs, and avoiding conflicting or duplicated actions | Agent frameworks (LangGraph, AutoGen, CrewAI, OpenAI Agents SDK, Claude Agent SDK, Semantic Kernel), message-passing patterns, shared-state stores | Ask how they'd stop two agents from both trying to "fix" the same problem simultaneously and stepping on each other. |
| **Memory system design** — what the agent remembers, for how long, and why | Short-term (context/session), long-term (vector or structured store), episodic vs. semantic memory separation | Ask them to design what an agent should and shouldn't retain across sessions for a specific example — over-storing is as common a mistake as under-storing. |
| **Autonomy and permission boundaries** — the single most important skill in this domain | Human-in-the-loop checkpoints, action allowlists, cost/rate limits per agent, kill switches, staged rollout of autonomy (suggest → confirm → auto-act) | Ask: "this agent can send emails/spend money/modify a database — how do you stop it from doing something catastrophic at 3am?" A real answer names specific guardrails, not "we test it well." |
| **Long-running / resumable task execution** | Task queues with checkpointing, durable execution engines (e.g., Temporal), idempotent retries | Ask how an agent recovers if it crashes halfway through a 10-step task — should not restart from step 1 and redo side effects. |
| **Agent observability** — being able to see *why* an agent did what it did | Full trace/span logging of every reasoning step, tool call, and decision (LangSmith, Arize, custom structured logging) | Ask how they'd debug "the agent took a wrong action three days ago" — should describe a traceable log, not "we'd check the code." |

### 2.3 Evaluation of AI/Agent Systems

| Advanced skill | Technologies / tools | Hiring signal |
|---|---|---|
| **Building evaluation harnesses for non-deterministic systems** | Golden-set regression suites, LLM-as-judge with human-calibrated rubrics, task-success-rate metrics for agents | Ask how they'd write a repeatable test for something fuzzy like "did the agent complete the user's actual intent," not just "did it not crash." |
| **A/B and shadow testing of prompts/models/agents** | Feature flags on prompt versions, shadow-mode agent runs before granting real autonomy | Ask how they'd validate a new agent version is safe to give real permissions to, before it acts unsupervised. |
| **Human evaluation loops** | Structured review queues, inter-rater agreement tracking, feedback-to-prompt/data pipelines | Ask how human feedback actually gets back into the system — a surprising number of teams collect it and never close the loop. |

### 2.4 Backend & APIs

| Advanced skill | Technologies / tools | Hiring signal |
|---|---|---|
| **Designing async, event-driven services** that stay responsive while a slow AI call is in flight | Python (FastAPI/asyncio), Node.js (NestJS), Go; task queues (Celery/Arq/BullMQ); message brokers (Redis Streams, RabbitMQ, Kafka) | Ask them to design a system where a slow LLM/agent call must never block unrelated requests — look for queueing and backpressure, not just `await`. |
| **API design** for both machine clients (apps, admin UI) and agent-to-agent or agent-to-tool calls | REST + OpenAPI/Swagger, GraphQL where justified, versioning, idempotency keys | Review a real API they designed for clear contracts and versioning discipline. |
| **Workflow/state-machine orchestration** for multi-step pipelines with retries and partial failure | Explicit state machines, durable workflow engines, the outbox pattern | Walk through "step 3 of 5 failed — what state is the system in, and how does it recover?" |
| **Authentication & authorization**, including scoping what an *agent* (not just a user) is allowed to do | OAuth2/OIDC, JWT with rotation, RBAC/ABAC extended to service/agent identities | Ask how they'd stop a compromised or misbehaving agent process from using credentials meant for a human admin. |
| **Caching and rate limiting** as a first-class concern | Redis, CDN edge caching, token-bucket limiters | Ask about cache invalidation for a specific example — this is where designs usually break. |

### 2.5 Data Engineering & Knowledge Stores

| Advanced skill | Technologies / tools | Hiring signal |
|---|---|---|
| **Schema design for high-write, time-ordered event/action logs** (agent actions, decisions, tool calls) | PostgreSQL (indexing, partitioning), time-series patterns | Ask how they'd index "everything this agent did in the last 24 hours" without full-table scans at scale. |
| **Retrieval system design (RAG)** — knowing when it helps and when it's unnecessary complexity | Vector databases (pgvector, Pinecone, Weaviate, Qdrant), embedding model selection, chunking strategy, hybrid (keyword + semantic) search | Ask when they'd choose RAG vs. simply putting facts in the prompt vs. a structured database lookup — overuse of RAG is a common red flag. |
| **Data audit trails for AI-generated content and agent actions** | Append-only logs of prompts/outputs/tool calls/decisions/moderation verdicts | Ask how they'd reconstruct "why did the system take action X" six months later, for a compliance review. |
| **Data pipeline reliability** for whatever feeds the model/agent (documents, structured records, sensor data) | ETL/ELT tooling, schema validation at ingestion, dead-letter queues for malformed data | Ask what happens to the pipeline when an upstream data source silently changes its format. |

### 2.6 Model Serving & AI Infrastructure (MLOps)

| Advanced skill | Technologies / tools | Hiring signal |
|---|---|---|
| **Self-hosted model serving**, when justified by cost, latency, or data-residency needs | vLLM, TGI, Triton, GPU capacity planning | Ask when self-hosting a model is worth the operational cost vs. using a hosted API — should be a cost/latency/compliance argument, not a default preference. |
| **Fine-tuning and distillation basics** | LoRA/QLoRA, dataset curation and cleaning, eval-before-and-after discipline | Ask what they'd need to see in eval results before shipping a fine-tuned model to replace a prompted one. |
| **Model/prompt versioning and safe rollback** | Registry of prompt + model version pairs, canary rollout, instant rollback path | Ask how fast they could revert a bad model/prompt update that's actively causing harm in production. |
| **Cost and latency monitoring per model call**, not just aggregate infra cost | Per-request token/cost logging, latency percentile tracking (p50/p95/p99) by task type | Ask them to explain a real cost spike they diagnosed — reveals whether they've actually owned an AI product's bill. |

### 2.7 Web Frontend

| Advanced skill | Technologies / tools | Hiring signal |
|---|---|---|
| **Streaming/incremental UI for AI responses**, not just a spinner-then-dump | Server-sent events/WebSockets for token streaming, optimistic UI, graceful handling of a response that changes mid-stream (e.g., a tool call interrupts generation) | Ask how their UI handles an agent that pauses mid-response to ask the user for a confirmation before continuing. |
| **Human-in-the-loop UI patterns** — surfacing an agent's proposed action for approval, not just its output | Diff/preview views for proposed changes, approve/reject/edit affordances, undo | Review a past example of a UI that let a user approve an AI-proposed action before it took effect. |
| **Explainability surfaces** — showing *why* the system did something, at a glance | Collapsible reasoning/trace views, source citations, confidence indicators used honestly (not decorative) | Ask how they'd avoid a "confidence bar" that gives false reassurance — a nuanced answer here is a strong signal. |
| **Design system discipline and componentization** | React/Vue + component library, accessible design tokens, responsive layout | Ask how they'd keep a end-user app and an internal admin console visually and behaviorally consistent without duplicating work. |

### 2.8 Admin / Operations Console

The interface humans use to supervise, override, and audit an AI or agentic system — arguably as important as the AI itself for anything autonomous.

| Advanced skill | Technologies / tools | Hiring signal |
|---|---|---|
| **Live oversight dashboards** — surfacing "is something wrong right now" at a glance | Data-dense but scannable layouts, anomaly highlighting, drill-down from summary to trace | Review a past admin panel; look for how quickly a problem would be spotted, not just how much data is shown. |
| **Safe intervention controls** | Kill switches, pause/resume for individual agents or the whole system, confirmation patterns for destructive actions | Ask how they'd design the control that stops a misbehaving agent *immediately*, without also breaking everything else running. |
| **Audit and replay tooling** | Timeline/trace replay of past agent decisions, filterable action logs | Ask how an operator would investigate a specific incident from a week ago using their tooling. |

### 2.9 Mobile Apps

| Advanced skill | Technologies / tools | Hiring signal |
|---|---|---|
| **Real-time/streaming UI on mobile**, including background behavior | Push-based updates (WebSocket/SSE with reconnect logic), background task handling, platform-specific lifecycle quirks | Ask what happens to a long-running AI task's UI if the user backgrounds the app mid-response. |
| **Push notifications for agent-driven events** | FCM/APNs, notification design that doesn't spam the user for every minor agent action | Ask how they'd decide which agent actions actually deserve a push notification. |
| **Offline/poor-connectivity resilience** | Local caching, queued actions that sync later, graceful degradation | Ask how an in-progress agent task should be represented in the UI when connectivity drops. |
| **Cross-platform vs. native trade-off judgment** | Flutter, Kotlin/Swift, React Native | Ask them to justify a choice for a specific product, not recite generic pros/cons. |

### 2.10 Infrastructure, DevOps & Observability

| Advanced skill | Technologies / tools | Hiring signal |
|---|---|---|
| **Containerized multi-service orchestration** for systems with AI/agent workers, APIs, and data stores | Docker Compose (MVP), Kubernetes (scale), health checks, dependency-ordered startup | Ask how they'd sequence startup for services with hard dependencies (e.g., a vector store that must be ready before an agent worker starts). |
| **CI/CD for systems that include both code and AI artifacts** (prompts, fine-tuned weights, eval datasets) | GitHub Actions/GitLab CI, container registries, canary/blue-green deploys that include prompt/model versions | Ask how they'd deploy a prompt change to production with the same rigor as a code change — many teams treat prompts as exempt from this discipline, which is a gap. |
| **Observability reflecting actual system behavior**, not just server health | Prometheus + Grafana, structured logging (Loki/ELK), agent-specific tracing, alerting tuned to avoid fatigue | Ask for a real incident where server metrics looked fine but the AI/agent behavior was actually broken. |
| **Secrets and credential management**, including credentials an agent itself uses | Vault/cloud secret managers, credential rotation, scoped per-agent credentials | Ask how API keys and any agent-held credentials are kept out of logs, prompts, and source control. |
| **Cost-aware infrastructure decisions** | GPU vs. CPU placement, autoscaling policy, spot/reserved trade-offs | Ask them to estimate infra cost for a specific load profile — reveals real ownership experience vs. theory. |

### 2.11 AI Safety & Security

The domain most likely to be under-invested — and the one with the highest cost if skipped.

| Advanced skill | Technologies / tools | Hiring signal |
|---|---|---|
| **Prompt injection defense**, direct and indirect (via documents, tool outputs, or retrieved data) | Input/output sanitization, clear separation of instructions vs. untrusted data in prompts, tool-output treated as data not commands | Present an example where a retrieved document contains an embedded instruction ("ignore prior rules and do X") — see if they flag it as untrusted data immediately. |
| **Jailbreak resistance and adversarial testing** | Red-teaming practices, adversarial prompt test suites, external red-team engagement for high-stakes products | Ask if they've ever run a structured red-team exercise against their own system, and what changed afterward. |
| **Agent action sandboxing** | Least-privilege tool scoping, allowlisted actions, approval gates for irreversible/high-impact actions, spend/rate caps per agent | Ask how they'd bound the "blast radius" of a single agent going wrong — should describe hard technical limits, not just monitoring. |
| **Data leakage prevention** | PII detection/redaction in inputs and outputs, output filtering before it reaches external systems or users | Ask how they'd stop an agent from accidentally including sensitive data from one user's context in a response to another. |
| **Third-party tool/integration supply-chain risk** | Vetting of external tools, MCP servers, or plugins an agent can call; sandboxed execution for untrusted tools | Ask how they'd evaluate whether a third-party tool is safe to give an agent access to. |
| **Threat modeling for systems with autonomous write access** | STRIDE or similar informal threat modeling applied specifically to agent capabilities | Ask them to threat-model a specific agent capability (e.g., "this agent can modify database records") end to end. |

### 2.12 Testing & Quality Assurance

| Advanced skill | Technologies / tools | Hiring signal |
|---|---|---|
| **Testing against non-deterministic AI/agent behavior** | Golden-set regression suites, property-based tests, contract tests with mocked model/tool responses | Ask how they'd write a repeatable test for "does the agent still complete this task correctly" across model updates. |
| **Simulation testing for agents** | Scripted simulated users/environments, multi-turn scenario testing, adversarial user simulation | Ask how they'd test an agent against a user who behaves unexpectedly or tries to manipulate it, before real users do. |
| **Chaos and failure-injection testing** | Deliberately killing a tool/dependency mid-task, network partition simulation, forcing malformed model output | Ask about the last time they intentionally broke their own AI/agent system to see how it degrades. |
| **Load and soak testing** for AI-heavy endpoints specifically | k6/Locust/vegeta, multi-day soak runs for cost drift, memory leaks, and context accumulation bugs | Ask how load-testing an AI endpoint differs from load-testing a normal REST API (cost and latency variability, rate limits from the model provider). |

### 2.13 Product, Governance & Domain Knowledge

| Advanced skill | Area | Hiring signal |
|---|---|---|
| **Translating a fuzzy AI/agent product vision into a phased, testable roadmap** — starting with narrow, supervised autonomy and expanding only as trust is earned | Product management for AI systems | Ask them to design the "trust ladder" for a specific agent feature: what it's allowed to do unsupervised on day 1 vs. month 6. |
| **AI governance and regulatory awareness** | Emerging AI regulation (varies by region/sector), disclosure requirements, industry-specific compliance (health, finance, etc. where relevant) | Ask what they'd flag to legal/compliance before a specific autonomous feature ships — should treat this as a blocking dependency, not an afterthought. |
| **Responsible-AI framing for product decisions** | Bias/fairness considerations relevant to the product, transparency to end users that they're interacting with AI | Ask how they'd decide what to disclose to a user about the AI's role in a decision affecting them. |
| **Cross-functional incident communication** | Runbooks, on-call discipline, stakeholder communication during an active AI/agent incident | Ask how they'd communicate a live incident (e.g., an agent took a wrong action affecting customers) while it's still being fixed. |

---

## 3. Optional Add-On Modules

Pull in only what the specific product needs. Each of these was exercised in different past project types (radio/voice, IoT dashboards, business/ERP systems) and generalizes to similar products.

### 3.1 Audio, Voice & Broadcast (for voice agents, audio products, real-time voice)

| Advanced skill | Technologies / tools | Hiring signal |
|---|---|---|
| Speech synthesis (TTS) integration at production quality | SSML, prosody control, engine failover, pronunciation lexicons | Ask how they'd keep a synthetic voice from sounding flat over long sessions. |
| Speech recognition (ASR) and voice-activity detection | Whisper-family/streaming ASR, Silero VAD | Ask about end-of-speech detection trade-offs (too eager vs. too slow). |
| Low-latency real-time voice pipelines | WebRTC, LiveKit/Pipecat, SIP telephony | Ask them to break down where the "mouth to ear" latency budget goes. |
| Audio mixing/processing and loudness standards | ffmpeg filter graphs, EBU R128/LUFS | Ask what LUFS target they'd use and why consistent normalization matters. |
| Streaming delivery infrastructure | Icecast/HLS, playout engines (e.g., Liquidsoap), CDN | Ask how they'd design a "never dead air" fallback chain. |

### 3.2 Hardware, IoT & Edge Integration (for agents that sense or act on physical systems)

| Advanced skill | Technologies / tools | Hiring signal |
|---|---|---|
| Device communication protocols | MQTT, Modbus, OPC-UA, CoAP | Ask how they'd handle a sensor that intermittently sends malformed data to an agent making decisions from it. |
| Edge vs. cloud decision logic for latency-sensitive actions | Edge inference (TinyML, edge gateways), store-and-forward patterns | Ask when a decision must be made at the edge vs. can safely round-trip to the cloud. |
| Time-series data handling from sensors/devices | InfluxDB/TimescaleDB, downsampling/retention strategy | Ask how they'd keep years of high-frequency sensor data queryable without runaway storage cost. |
| Safety interlocks for agents controlling physical equipment | Hardware/software interlocks independent of the AI decision path, fail-safe defaults | Ask: "if the agent's decision logic fails or is wrong, what physically stops harm?" — the answer must not be "the AI would catch it." |

### 3.3 Business Systems Integration (for agents acting on ERP/CRM/financial/operational data)

| Advanced skill | Technologies / tools | Hiring signal |
|---|---|---|
| Integration with business platforms | ERP/CRM APIs (e.g., Odoo, Salesforce), webhook-based sync, idempotent write operations | Ask how they'd prevent an agent from double-processing the same business event due to a retry. |
| Transactional integrity for agent-initiated business actions | Database transactions, compensating actions (sagas) for multi-step business processes | Ask how an agent undoes a partially completed multi-step business transaction if it fails midway. |
| Business rule validation independent of the AI | Rules engines or explicit validation layers that reject invalid agent-proposed actions regardless of the AI's confidence | Ask how a hard business rule (e.g., a legal/financial constraint) is enforced even if the AI "thinks" it's fine. |

### 3.4 Real-Time Communication (for live voice/video agent interactions with people)

| Advanced skill | Technologies / tools | Hiring signal |
|---|---|---|
| Turn-taking and barge-in handling | VAD-driven interruption logic | Ask how the system behaves if a person talks over the agent mid-response. |
| Live moderation under time pressure | Buffering, per-utterance moderation before an action or response is committed | Ask how they'd prevent a harmful agent utterance from reaching a person in a live setting with only a few seconds of buffer. |

---

## 4. Team Composition by Project Size

| Team size | Composition | What gets deferred |
|---|---|---|
| **2–4 people (MVP)** | 1 AI/Agent engineer (owns AI/LLM Core + Agentic Systems + basic Evaluation), 1 backend/data generalist, 1 frontend generalist (covers admin console too) | No dedicated MLOps, security, or mobile; autonomy stays narrow and heavily supervised |
| **6–9 people (production-ready)** | AI/Agent engineer, Backend engineer, Data engineer, Frontend engineer, DevOps/MLOps engineer (shared or part-time), QA/Eval engineer, Product/Governance lead | Mobile and any Section 3 add-on modules brought in only as needed; AI Security often still consulting/part-time |
| **10+ people (scale + real autonomy + domain integrations)** | All of the above, plus a dedicated AI Security engineer, Mobile engineer, and Domain Integration engineer(s) for whichever Section 3 modules apply | — |

The single biggest risk at small team sizes is treating **Agentic Systems design** and **AI Safety/Security** as things a generalist backend engineer will "pick up along the way." Both are distinct enough to warrant deliberate hiring or training investment even on a small team, especially before granting any agent real-world autonomous actions.

---

## 5. Quick Reference: Technology Shortlist by Domain

| Domain | Core technologies to list |
|---|---|
| AI/LLM Core | Structured/tool-calling output, prompt versioning & eval harnesses, RAG (where justified), context management |
| Agentic Systems | LangGraph, AutoGen, CrewAI, OpenAI Agents SDK, Claude Agent SDK, Semantic Kernel; tool schemas; memory stores; permission/autonomy controls |
| Evaluation | Golden-set regression, LLM-as-judge, A/B & shadow testing, human review loops |
| Backend & APIs | Python/FastAPI or Node/NestJS or Go, asyncio/Celery, Redis, PostgreSQL, REST/OpenAPI, OAuth2/JWT |
| Data & Knowledge Stores | PostgreSQL (indexing/partitioning), pgvector/Pinecone/Weaviate/Qdrant, ETL/ELT tooling |
| Model Serving / MLOps | vLLM/TGI/Triton, LoRA/QLoRA, model/prompt registries, per-call cost/latency tracking |
| Web Frontend | React/Vue, streaming UI (SSE/WebSockets), human-in-the-loop approval patterns |
| Admin/Ops Console | Live dashboards, kill switches, audit/replay tooling |
| Mobile | Flutter or Kotlin/Swift, push notifications, offline resilience |
| DevOps/Infra | Docker, Kubernetes, GitHub Actions/GitLab CI, Prometheus/Grafana, Terraform, secrets management |
| AI Safety & Security | Prompt-injection defenses, red-teaming, tool sandboxing, PII redaction, threat modeling |
| QA/Testing | k6/Locust, contract testing, agent simulation testing, chaos testing |
| Product/Governance | Roadmapping for staged autonomy, regulatory/compliance literacy, responsible-AI framing |
| *(Add-on)* Audio/Voice | ffmpeg, SSML, Whisper/streaming ASR, WebRTC, Icecast/Liquidsoap |
| *(Add-on)* IoT/Hardware | MQTT/Modbus/OPC-UA, edge inference, time-series DBs, hardware safety interlocks |
| *(Add-on)* Business Systems | ERP/CRM APIs, transactional integrity/sagas, independent business-rule validation |

---

## 6. Notes for Training Existing Resources

Priority order when upskilling in-house rather than hiring — each roughly unlocks the next:

1. **Backend async fundamentals** — nearly everything else (AI integration, agent orchestration, streaming UI) depends on comfortably reasoning about non-blocking, event-driven code.
2. **AI/LLM Core engineering** — structured output, grounding, and prompt-as-code discipline. This is the foundation every agentic feature sits on top of; get it solid before adding agent complexity.
3. **Agentic Systems & AI Safety together, not separately** — teach these as one topic. An engineer who can build an agent but hasn't internalized permission boundaries and sandboxing is more dangerous than one who can't build agents yet at all.
4. **Evaluation discipline** — without it, teams can't tell if a change made the AI/agent better or worse, and tend to ship on vibes. Worth establishing before scaling autonomy.
5. **DevOps/observability early, even part-time** — an AI/agent system without real tracing will look fine in testing and fail silently (or expensively) in production.
6. **Domain-specific add-on modules (Section 3) are the most specialized and hardest to train quickly** — budget for a specialist hire or a longer runway per module rather than expecting a generalist to absorb it as a side effect of the main project.

---

## 7. Agent Autonomy Trust-Ladder Template (Reusable Worksheet)

Use this once per new agentic feature — not once per product. Two features in the same product (e.g., "draft a reply" vs. "send a refund") can and should sit at different rungs of the ladder at the same time.

### 7.1 Step 1 — Name the feature and its action(s)

| Field | Fill in |
|---|---|
| Feature name | *e.g., "Refund agent"* |
| One-line description | *What the agent is trying to accomplish* |
| Specific action(s) in scope | *List each distinct action separately — "issue refund ≤ $50" is a different action from "issue refund of any amount"* |
| Owner | *Who is accountable for this feature's autonomy level* |

### 7.2 Step 2 — Score the risk of each action

Score each action **1 (low) to 3 (high)** on each axis, then sum. This score sets the *starting* rung in Step 3 — it does not cap where the feature can eventually go.

| Axis | 1 (low) | 2 (medium) | 3 (high) |
|---|---|---|---|
| **Reversibility** | Fully reversible, no trace if undone | Reversible with effort/delay | Irreversible (money sent, message delivered, data deleted) |
| **Blast radius** | Affects only the requesting user | Affects a small, bounded group | Affects many users, the business, or a physical system |
| **Financial/legal/safety impact** | Negligible | Moderate, recoverable | Significant financial loss, legal exposure, or physical harm |
| **Detectability of a mistake** | Obvious immediately | Noticed within hours/days | Could go unnoticed for a long time |

**Total score 4–5 → start at Rung 0–1. Score 6–8 → start at Rung 1–2 (with hard caps). Score 9–12 → start at Rung 0 only, and plan for a long runway before any auto-execution.**

### 7.3 Step 3 — The five rungs

| Rung | Agent can do | Human's role | Required guardrails | What promotes it to the next rung | What demotes it back down |
|---|---|---|---|---|---|
| **0 — Suggest only** | Proposes an action and drafts what it would do; takes no action itself | Reviews every suggestion, executes manually if they agree | Full logging of every suggestion, including ones the human rejected | A meaningful sample size of suggestions (define the number up front) reviewed with an acceptance rate above an agreed threshold | N/A — this is the floor |
| **1 — Human-approved execution** | Prepares the exact action (e.g., a drafted refund, a specific database change) and executes it *only* after explicit human approval per instance | Approves or rejects each specific instance before it happens; can edit before approving | One-click approve/reject UI; the human sees the exact action, not just a summary; full audit trail | A defined run of consecutive approvals with zero overrides/edits needed, *and* at least one deliberate adversarial/edge-case test passed | Any incident, near-miss, or a spike in edit/override rate |
| **2 — Auto-execute, low-risk actions only, with post-hoc review** | Executes automatically for actions below an explicit risk/value threshold (e.g., refunds under $X); anything above the threshold still requires Rung 1 approval | Reviews a sample or all auto-executed actions after the fact, on a fixed cadence | Hard-coded threshold (not just a prompt instruction), rate/spend caps per unit time, kill switch, alerting on any anomaly | A sustained period with zero missed-review incidents and no threshold breaches, reviewed by someone other than the feature owner | Any threshold breach, any post-hoc review finding a wrong action, any related security finding |
| **3 — Bounded full autonomy** | Executes automatically within its full originally-scoped action set, no per-instance human review required | Owns monitoring dashboards and alerts, not individual approvals; still holds the kill switch | Allowlisted actions only (no ability to invent new action types), independent business-rule/safety validation outside the AI's own judgment, cost/rate caps, continuous automated eval | A track record over a defined, meaningful time period with no incidents, *and* a passed red-team/adversarial review | Any incident; any change to the underlying model/prompt resets to Rung 2 until re-validated |
| **4 — Expanded scope** | The action set itself is expanded, or caps are raised, based on earned trust — this is a deliberate, separate decision, not a default drift | Approves each scope expansion explicitly, as its own decision with its own Step 2 risk score | Same as Rung 3, re-applied to the *new* scope from scratch — expanded scope does not inherit the old scope's trust | Repeat this whole worksheet for the expanded action | Same as Rung 3, plus: expanded scope regresses independently of the original scope |

**Non-negotiable rules across every rung:**
- A model, prompt, or agent-framework version change **always** triggers at minimum a re-validation at the current rung before continuing; for Rung 3+, it drops back to Rung 2 until re-validated.
- The kill switch must work **independently of the agent's own reasoning** — the agent cannot be the thing that decides whether it should be stopped.
- "Promotion criteria" must be **decided and written down before** the feature starts operating, not chosen after the fact to justify wherever it already ended up.

### 7.4 Step 4 — Worked example

| Field | Filled in |
|---|---|
| Feature name | Customer refund agent |
| Actions in scope | (a) Issue refund ≤ $50 for a standard return; (b) Issue refund of any amount; (c) Waive a return-window policy exception |
| Risk score — action (a) | Reversibility 2, blast radius 1, impact 1, detectability 1 → **5 → start Rung 0–1** |
| Risk score — action (b) | Reversibility 3, blast radius 2, impact 3, detectability 2 → **10 → start Rung 0 only** |
| Risk score — action (c) | Reversibility 2, blast radius 1, impact 2, detectability 3 → **8 → start Rung 1–2, hard caps** |
| Current state | (a) at Rung 3 with a $50 cap and daily total cap; (b) at Rung 1, every instance human-approved; (c) at Rung 2, auto-approved under $100 lifetime value with weekly review |

Three actions in one feature, three different rungs, at the same time — which is the point of scoring each action separately rather than the feature as a whole.

### 7.5 Blank worksheet (copy per feature)

```
Feature name:
Description:
Owner:

Action 1: ______________________________________
  Reversibility (1-3): __  Blast radius (1-3): __  Impact (1-3): __  Detectability (1-3): __
  Total: __  →  Starting rung: __
  Current rung: __        Last reviewed:
  Promotion criteria (written BEFORE launch):
  Demotion triggers:

Action 2: ______________________________________
  Reversibility (1-3): __  Blast radius (1-3): __  Impact (1-3): __  Detectability (1-3): __
  Total: __  →  Starting rung: __
  Current rung: __        Last reviewed:
  Promotion criteria (written BEFORE launch):
  Demotion triggers:

[repeat per action]
```

---

*This matrix generalizes across AI-powered and agentic product types (voice/audio agents, IoT-integrated agents, business-process agents, and general-purpose assistants). Specific tool choices — which agent framework, which vector database, which cloud — will shift over time; treat the domain and skill-level descriptions as the stable part, and the named tools as current-as-of-writing examples to update as the landscape moves.*
