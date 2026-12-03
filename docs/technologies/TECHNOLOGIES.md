# Arffy AI-RJ: Comprehensive Technology Deep-Dive
**Architectural Specification: Google ADK Multi-Agent, Model Context Protocol (MCP), Retrieval-Augmented Generation (RAG), Audio DSP, and Model Hosting Architecture**

---

## 1. Executive Summary

Arffy **AI-RJ** is an enterprise-grade autonomous 24×7 AI Radio Jockey station. Unlike simple playlist shufflers or static text-to-speech loops, AI-RJ combines continuous broadcast engineering with modern agentic AI architecture:

1. **Multi-Agent Orchestration**: Built on the **Google Agent Development Kit (ADK)**, coordinating specialized agents (`dj_agent`, `break_agent`, `moderation_agent`, `station_supervisor`).
2. **Model Context Protocol (MCP)**: Standardized tool fabric running over JSON-RPC stdio subprocesses to expose music catalog, weather, listener dedications, and playout telemetry.
3. **Retrieval-Augmented Generation (RAG)**: A deterministic TF-IDF cosine-similarity knowledge base grounding the persona bible and station trivia to eliminate hallucinations.
4. **Broadcast Audio DSP**: Sub-second sidechain compression ducking and EBU R128 (-16 LUFS) broadcast normalization using FFmpeg filtergraphs.
5. **Continuous Playout Engine**: A 10-minute lookahead buffer (`TARGET_BUFFER_S=600`) feeding Liquidsoap telnet dynamic queues and streaming live via Icecast 2 with safe-playlist fallback.

```mermaid
flowchart TB
    subgraph StationCore ["Station Playout Loop (station.py)"]
        CLOCK["Clock Pattern Scheduler\n(link, plain, break, plain, plain)"]
        BUFFER["Lookahead Buffer Manager\n(TARGET_BUFFER_S = 600s)"]
        RENDERER["Slot Renderer\n(Audio Mixing & Normalization)"]
    end

    subgraph LLM_ADK ["Google ADK Multi-Agent Layer (adk_llm.py)"]
        SUPERVISOR["Station Supervisor\n(Conversational Ops Assistant)"]
        DJ_AGENT["DJ Agent\n(Talk-over Intro Script)"]
        BREAK_AGENT["Break Agent\n(Weather, Time & Dedication)"]
        MOD_AGENT["Moderation Agent\n(Least-Privilege Gatekeeper)"]
    end

    subgraph MCP_Layer ["Model Context Protocol (MCP) Servers"]
        MCP_MUSIC["Music MCP Server\n(:catalog, :facts, :pick)"]
        MCP_WEATHER["Weather MCP Server\n(:current_conditions)"]
        MCP_LISTENER["Listener MCP Server\n(:requests, :moderation)"]
        MCP_PLAYOUT["Playout MCP Server\n(:buffer, :status.json)"]
    end

    subgraph RAG_Layer ["Grounding & Knowledge Base"]
        RAG["RAG Vector Store (rag_store.py)\nTF-IDF + Cosine Similarity\n(Persona Bible & Trivia)"]
    end

    subgraph AudioPlayout ["Audio Playout & Streaming Stack"]
        FFMPEG["FFmpeg DSP Filtergraph\n(Sidechain Ducking & -16 LUFS)"]
        LIQUIDSOAP["Liquidsoap Playout Engine\n(Telnet Dynamic Queue :1234)"]
        ICECAST["Icecast 2 Streaming Server\n(:8000 /live.mp3)"]
    end

    CLOCK --> BUFFER --> RENDERER
    RENDERER --> DJ_AGENT
    RENDERER --> BREAK_AGENT
    SUPERVISOR -.->|AgentTool| DJ_AGENT
    SUPERVISOR -.->|AgentTool| BREAK_AGENT

    DJ_AGENT --> MOD_AGENT
    BREAK_AGENT --> MOD_AGENT

    DJ_AGENT --> MCP_MUSIC
    DJ_AGENT --> MCP_LISTENER
    DJ_AGENT --> RAG

    BREAK_AGENT --> MCP_WEATHER
    BREAK_AGENT --> MCP_LISTENER
    BREAK_AGENT --> MCP_MUSIC

    SUPERVISOR --> MCP_PLAYOUT
    SUPERVISOR --> MCP_MUSIC

    RENDERER --> FFMPEG --> LIQUIDSOAP --> ICECAST
```

---

## 2. Multi-Agent Architecture via Google Agent Development Kit (ADK)

### Architecture Overview
The multi-agent system is implemented in `orchestrator/adk/`. Rather than forcing a single monolithic LLM prompt to remember station rules, music facts, time, weather, and listener dedications simultaneously, AI-RJ utilizes specialized agents designed for distinct operational roles:

1. **`dj_agent`** (`orchestrator/adk/agents/dj_agent.py`):
   - **Role**: Generates the spoken line introducing the next track over its instrumental intro.
   - **Constraints**: Strict word budget (calculated from the track's `intro_ms`), emotion modulation (`excited`, `warm`, `calm`, `playful`), must mention song title, cannot invent ungrounded facts.
2. **`break_agent`** (`orchestrator/adk/agents/break_agent.py`):
   - **Role**: Produces station ID breaks announcing the current station time, weather conditions, upcoming tracks, and listener shout-outs.
3. **`moderation_agent`** (`orchestrator/adk/agents/moderation_agent.py`):
   - **Role**: Operates under least-privilege principles to inspect listener-submitted messages against profanity, sensitive topics, and safety guidelines.
4. **`station_supervisor`** (`orchestrator/adk/agents/station_supervisor.py`):
   - **Role**: A conversational administrative interface for human station producers to query live status, draft sample links, and queue dedications.

```mermaid
sequenceDiagram
    participant Station as station.py (Clock Loop)
    participant Adk as AdkLLM
    participant DJ as dj_agent
    participant MCP as Music MCP Server
    participant RAG as RAG Store
    participant Mod as moderation_agent
    participant Guard as rj_poc.check_script

    Station->>Adk: generate(ctx: song_intro, max_words: 25)
    Adk->>DJ: Run 1 Turn with context
    DJ->>MCP: pick_next_track() / get_track_facts()
    MCP-->>DJ: Verified facts & intro length
    DJ->>RAG: recall_persona_or_trivia()
    RAG-->>DJ: Persona tone & style anchor
    opt Dedication Present
        DJ->>Mod: moderate_text(dedication_msg)
        Mod-->>DJ: APPROVED / REJECTED
    end
    DJ-->>Adk: DjLine(text, emotion, used_facts)
    Adk->>Guard: Verify word budget, banned words & song title
    Guard-->>Station: Approved script for audio mixing
```

### Source File References & Code Excerpts

#### `orchestrator/adk/agents/dj_agent.py`
The `dj_agent` uses Pydantic structured output (`DjLine`) and integrates MCP toolsets alongside the moderation sub-agent:

```python
# Source: orchestrator/adk/agents/dj_agent.py
class DjLine(BaseModel):
    text: str = Field(description="The on-air line, short enough to fit the given word budget")
    emotion: str = Field(description="excited, warm, calm, or playful")
    used_facts: list[str] = Field(default_factory=list,
                                  description="Exact fact strings copied from get_track_facts output, if any were used")

dj_agent = Agent(
    name="dj_agent",
    model=MODEL,
    description="Writes the on-air line introducing the next song over its instrumental intro.",
    instruction=(
        "You are RJ Nila, a warm, witty AI radio host. You will be told the max_words budget "
        "and whether there is a pending dedication to include.\n"
        "1. Call pick_next_track (or use the track info given to you if already picked) to know "
        "what's playing next.\n"
        "2. Optionally call get_track_facts or recall_persona_or_trivia for something true to say — "
        "never state a fact you did not get from a tool.\n"
        "3. If a dedication/listener message is provided, you MUST call the moderation_agent tool "
        "on it first. If it comes back REJECT, do not mention it at all and write a plain link instead.\n"
        "4. Write ONE short spoken line, at or under max_words, mentioning the song title. "
        "No markdown, no emojis, no URLs, no politics/medical/financial advice, no profanity.\n"
        "5. Return it in the required structured format, with used_facts containing only exact "
        "strings you got from a tool."
    ),
    tools=[music_toolset(), listener_toolset(tool_filter=["next_dedication"]),
           recall_persona_or_trivia, AgentTool(moderation_agent)],
    output_schema=DjLine,
)
```

#### `orchestrator/adk/agents/station_supervisor.py`
The supervisor demonstrates the **Agent-as-Tool pattern**, invoking specialized agents as tools:

```python
# Source: orchestrator/adk/agents/station_supervisor.py
station_supervisor = Agent(
    name="station_supervisor",
    model=MODEL,
    description="Conversational assistant for producers/admins operating the AI-RJ station.",
    instruction=(
        "You help a human producer operate an AI radio station. You can:\n"
        "- Report live station status (buffer level, safe mode, now playing) via station_status.\n"
        "- Look up or search the music catalog via the music tools.\n"
        "- Queue a new listener dedication via submit_request (it still needs separate moderator "
        "approval before it airs — say so).\n"
        "- Check the pending dedication queue via next_dedication...\n"
        "- Draft a sample on-air line by calling the dj_agent tool (for a song intro) or the "
        "break_agent tool (for a time/weather/dedication break)...\n"
    tools=[playout_toolset(), music_toolset(), listener_toolset(),
           AgentTool(dj_agent, skip_summarization=True), AgentTool(break_agent, skip_summarization=True)],
)
```

#### Reusable Multi-Agent Boilerplate Core (`orchestrator/adk/core/`)
To enable any upcoming Arffy product (HRMS, HMS, FOWMS, HRSAAS) to build multi-agent workflows without duplicate code, the core primitives are decoupled into `orchestrator/adk/core/`:

1. **`agent_builder.py`**: Standardized factory `create_agent(name, instruction, tools, output_schema)` that resolves model fallbacks and wraps child agents as tools (`as_agent_tool`).
2. **`mcp_builder.py`**: Reusable MCP server factory `create_mcp_server(name)` and stdio runner `run_stdio_transport(server)`.
3. **`rag_engine.py`**: Domain-agnostic `GenericVectorStore` offering zero-dependency TF-IDF cosine similarity indexing.
4. **`guardrails.py`**: Defense-in-depth `OutputGuardrail` and `run_with_retry` harness supporting retry-with-feedback loops and deterministic safe fallbacks.

For comprehensive architectural patterns and cloning instructions, refer to [`docs/architecture/AI_MULTI_AGENT_BOILERPLATE.md`](../architecture/AI_MULTI_AGENT_BOILERPLATE.md).

---

## 3. Model Context Protocol (MCP) Server Architecture

### Architectural Principles
The Model Context Protocol (MCP) standardizes how LLM agents interact with local tools, external databases, and running runtime services. Rather than baking bespoke API client logic into each agent, tools are isolated as independent JSON-RPC processes communicating over `stdio`.

Benefits in AI-RJ:
1. **Least-Privilege Isolation**: `moderation_agent` is passed a tool filter granting access *only* to `moderate_text`, preventing it from reading or modifying the dedication queue.
2. **Freshness & State Decoupling**: The `music_server` handles no-repeat rotation rules and dynamically reloads track metadata if files are added to disk without restarting the orchestrator.
3. **Playout Telemetry Inspection**: Agents can read live buffer depth and now-playing status without directly coupling to Liquidsoap sockets.

```mermaid
flowchart LR
    subgraph Agents ["Google ADK Agents"]
        DJ["dj_agent"]
        BRK["break_agent"]
        SUP["station_supervisor"]
        MOD["moderation_agent"]
    end

    subgraph MCP_Servers ["MCP Standardized Subprocesses (stdio JSON-RPC)"]
        MUSIC["music_server.py\n• search_tracks\n• get_track_facts\n• pick_next_track"]
        WEATHER["weather_server.py\n• get_weather"]
        LISTENER["listener_server.py\n• moderate_text\n• next_dedication\n• submit_request"]
        PLAYOUT["playout_server.py\n• station_status"]
    end

    DJ -->|music_toolset| MUSIC
    DJ -->|listener_toolset (next_dedication)| LISTENER
    BRK -->|weather_toolset| WEATHER
    BRK -->|listener_toolset| LISTENER
    SUP -->|playout_toolset| PLAYOUT
    SUP -->|music_toolset| MUSIC
    MOD -->|tool_filter: moderate_text| LISTENER
```

### Source File References & Code Excerpts

#### `orchestrator/adk/mcp_servers/music_server.py`
```python
# Source: orchestrator/adk/mcp_servers/music_server.py
@mcp.tool()
def search_tracks(query: str, limit: int = 5) -> list[dict]:
    """Search the music catalog by title, artist, or topic."""
    _reload_if_changed()
    q = query.lower()
    direct = [t for t in _tracks if q in t.title.lower() or q in t.artist.lower()]
    by_fact = {r["title"] for r in _kb.search(query, k=limit) if r.get("kind") == "song_fact"}
    seen, out = set(), []
    for t in direct + [t for t in _tracks if t.title in by_fact]:
        if t.title in seen:
            continue
        seen.add(t.title)
        out.append({"title": t.title, "artist": t.artist, "intro_ms": t.intro_ms})
        if len(out) >= limit:
            break
    return out

@mcp.tool()
def pick_next_track() -> dict:
    """Pick the next track following rotation rules (no artist/song repeat)."""
    _reload_if_changed()
    track = _selector.next_track()
    return {
        "title": track.title,
        "artist": track.artist,
        "duration_s": round(track.duration_s, 1),
        "intro_ms": track.intro_ms,
        "facts": list(track.facts or []),
    }
```

#### `orchestrator/adk/mcp_servers/listener_server.py`
```python
# Source: orchestrator/adk/mcp_servers/listener_server.py
@mcp.tool()
def moderate_text(text: str) -> dict:
    """Moderate arbitrary text against profanity, hate speech, and sensitive topics."""
    t = text.lower()
    for word in BANNED_WORDS:
        if word in t:
            return {"verdict": "REJECT", "reason": f"banned word: {word}"}
    return {"verdict": "APPROVE", "reason": "clean"}

@mcp.tool()
def next_dedication() -> dict | None:
    """Pop the next approved dedication from the queue for on-air broadcast."""
    # Pops from data/requests.jsonl atomically
```

---

## 4. Retrieval-Augmented Generation (RAG) Engine

### Design Principles
In live broadcasting, hallucination is unacceptable. An on-air host cannot invent trivia about an artist or state incorrect station branding.

AI-RJ implements a **zero-dependency, offline-first RAG vector engine** (`orchestrator/adk/rag_store.py`):
1. **TF-IDF + Cosine Similarity Vector Space**: Operates locally with zero network calls, external API dependencies, or GPU memory overhead.
2. **Document Indexing**: Ingests song facts, the station persona bible, and regional trivia.
3. **Structured Verification**: The output schema includes `used_facts`. The defense-in-depth validator in `rj_poc.check_script()` verifies that every item in `used_facts` was an exact string match from the RAG store or MCP tool.

```mermaid
flowchart TD
    subgraph Ingestion ["Knowledge Ingestion (rag_store.py)"]
        TRACKS["Track Catalog Facts\n(data/music/*.json)"]
        PERSONA["RJ Persona Bible\n(Nila: warm, witty, Bangalore)"]
        TRIVIA["Station Regional Trivia"]
    end

    subgraph Indexer ["TfidfIndex"]
        TOK["_tokenize(text)"]
        TF["Term Frequency (TF)"]
        IDF["Inverse Document Frequency (IDF)"]
        VEC["Normalized Vector Index (L2-norm)"]
    end

    subgraph Retrieval ["Query & Ranking"]
        Q["Agent Query\n(e.g., 'synthesizer weather')"]
        COS["Cosine Similarity Match (min_score: 0.05)"]
        RESULTS["Top-K Ranked Fact Snippets"]
    end

    TRACKS & PERSONA & TRIVIA --> TOK --> TF & IDF --> VEC
    Q --> COS
    VEC --> COS --> RESULTS
```

### Source File References & Code Excerpts

#### `orchestrator/adk/rag_store.py`
```python
# Source: orchestrator/adk/rag_store.py
class TfidfIndex:
    """Add documents, then search by cosine similarity over TF-IDF vectors."""

    def __init__(self):
        self.docs: list[Doc] = []
        self._df: Counter = Counter()
        self._vecs: list[dict[str, float]] = []
        self._dirty = True

    def search(self, query: str, k: int = 3, min_score: float = 0.05) -> list[dict]:
        if self._dirty:
            self._rebuild()
        if not self.docs:
            return []
        qtf = Counter(_tokenize(query))
        n = max(1, len(self.docs))
        qvec = {}
        for term, count in qtf.items():
            idf = math.log((n + 1) / (self._df.get(term, 0) + 1)) + 1
            qvec[term] = (1 + math.log(count)) * idf
        qnorm = math.sqrt(sum(v * v for v in qvec.values())) or 1.0
        qvec = {t: v / qnorm for t, v in qvec.items()}

        scored = []
        for doc, dvec in zip(self.docs, self._vecs):
            score = sum(qvec.get(t, 0.0) * w for t, w in dvec.items())
            if score >= min_score:
                scored.append((score, doc))
        scored.sort(key=lambda x: x[0], reverse=True)
        return [{"id": d.id, "text": d.text, "score": round(s, 4), **d.metadata}
                for s, d in scored[:k]]
```

---

## 5. Audio DSP: Sidechain Ducking & EBU R128 Normalization

### Playout DSP Engine (`orchestrator/rj_poc.py`)
In professional radio, an RJ speaks *over* the instrumental intro of a song. As soon as the RJ starts speaking, the background music volume drops (ducks) by -14 dB, stays steady during speech, and smoothly ramps back up to 100% just before the vocal line begins.

```mermaid
flowchart LR
    MUSIC_IN["Song Audio Track (FLAC/WAV)"]
    VOICE_IN["RJ Voice Track (TTS WAV)"]

    subgraph FFmpegFilterGraph ["FFmpeg Complex Filtergraph"]
        SPLIT["Split Audio Stream"]
        SC["sidechaincompress\n(threshold: 0.125, ratio: 4, attack: 15ms, release: 250ms)"]
        MIX["amix=inputs=2:duration=first:dropout_transition=2"]
        NORM["loudnorm=I=-16:TP=-1.5:LRA=11\n(EBU R128 Broadcast Normalization)"]
    end

    OUTPUT["Air-Ready Broadcast FLAC\n(Queued to Liquidsoap)"]

    MUSIC_IN --> SC
    VOICE_IN --> SC
    VOICE_IN --> MIX
    SC --> MIX
    MIX --> NORM --> OUTPUT
```

### FFmpeg Filter Chain Excerpt
```bash
# Conceptual Filtergraph executed via Python subprocess in rj_poc.py:
ffmpeg -y -i music.flac -i voice.wav -filter_complex \
"[0:a][1:a]sidechaincompress=threshold=0.125:ratio=4:attack=15:release=250[ducked]; \
 [ducked][1:a]amix=inputs=2:duration=first[mixed]; \
 [mixed]loudnorm=I=-16:TP=-1.5:LRA=11[out]" \
-map "[out]" output.flac
```

---

## 6. Station Playout & Lookahead Architecture

1. **Deterministic Clock Pattern**: The orchestrator schedules slots according to `CLOCK_PATTERN=link,plain,break,plain,plain`.
2. **Lookahead Buffer (`TARGET_BUFFER_S=600`)**: The orchestrator always maintains 10 minutes of rendered audio queued ahead in Liquidsoap.
3. **Playout Safe Mode**: If generation fails or buffer drops below safety thresholds, Liquidsoap falls back to a local loop of station jingles and licensed filler tracks without stream drop.

---

## 7. AI Models and Hosting Methods (Local & Kubernetes)

### Model Taxonomy & Selection

| Capability | Model | Provider / Engine | Purpose |
|---|---|---|---|
| **Primary LLM (Multi-Agent)** | Gemini 2.5 Flash / Pro | Google AI Studio / Vertex AI | Multi-agent reasoning, tool calling, fast JSON response |
| **Alternative LLM** | Claude 3.5 Sonnet | Anthropic API | High nuance script writing, structured output |
| **Local / Offline LLM** | Mistral 7B / Llama 3.1 8B | Ollama / vLLM / llama.cpp | On-premise air-gapped generation |
| **Deterministic LLM** | TemplateLLM | Built-in Python Engine | Offline, zero-key fast dev and testing |
| **Cloud Neural TTS** | Microsoft Neural Voices | Edge-TTS (`en-IN-NeerjaNeural`) | Broadcast-quality natural Indian English RJ voice |
| **Alternative Cloud TTS** | Cartesia / ElevenLabs | Dedicated Streaming API | Ultra-low latency voice synthesis |
| **Local Offline TTS** | Piper TTS / Coqui TTS | ONNX Runtime Engine | Fast local neural voice synthesis on CPU/GPU |

---

### Local Development Hosting

```mermaid
flowchart TD
    subgraph DevMachine ["Local Developer Workstation (Windows / Linux / macOS)"]
        CLI["./airj CLI / airj.ps1"]
        APP["Orchestrator Python Process"]

        subgraph LocalModelOptions ["Local Model Execution Options"]
            OLLAMA["Ollama Container (:11434)\n(Mistral 7B / Llama 3.1)"]
            TEMPLATE["TemplateLLM (Offline Built-in)"]
            CLOUD_API["Cloud Endpoint (Gemini / Claude API)"]
        end

        subgraph LocalTTS ["Local TTS Engine"]
            EDGE_TTS["Edge-TTS (Async Python Client)"]
            PIPER["Piper TTS (Local ONNX Binary)"]
        end
    end

    CLI --> APP
    APP --> OLLAMA
    APP --> TEMPLATE
    APP --> CLOUD_API
    APP --> EDGE_TTS
    APP --> PIPER
```

1. **Option 1: Cloud API (Fastest Setup)**:
   - Configure `.env`:
     ```ini
     LLM=adk
     GOOGLE_API_KEY=your_google_api_key_hereAIzaSy...
     ADK_MODEL=gemini-flash-latest
     ```
2. **Option 2: Local Ollama (Zero Cloud Dependency)**:
   - Run: `docker run -d -p 11434:11434 --name ollama ollama/ollama && docker exec ollama ollama run mistral`
   - Point `AdkLLM` or local agent to `http://localhost:11434/v1`.
3. **Option 3: Offline Template Mode (Zero Key, Instant Run)**:
   - Configure `.env`: `LLM=template`. Generates dynamic links deterministically.

---

### Production Kubernetes (K8s) Hosting Architecture

In an enterprise production deployment, the AI-RJ station is orchestrated across scalable Kubernetes pods:

```mermaid
flowchart TB
    subgraph K8sCluster ["Production Kubernetes Cluster (Namespace: ai-rj)"]
        INGRESS["Ingress Controller (NGINX / Traefik)\n• /live.mp3 -> Icecast:8000\n• /player -> Web:80\n• /admin -> Supervisor:8080"]

        subgraph PlayoutPods ["Station Streaming Pods"]
            ICE_POD["Icecast Deployment (1 Replica)\nMount: /live.mp3 (:8000)"]
            LIQ_POD["Liquidsoap StatefulSet (1 Replica)\nTelnet Queue (:1234) + Safe Fallback"]
            ORCH_POD["Orchestrator Pod (1 Replica)\nScheduler + Lookahead Manager"]
        end

        subgraph InferenceCluster ["GPU Node Pool (taint: sku=gpu)"]
            VLLM_POD["vLLM LLM Inference Service\n(Mistral-7B-Instruct / Qwen-2.5)\nNVIDIA A10G / L4 GPU (vLLM Engine)"]
            TTS_POD["Neural TTS Service (Piper / FastSpeech2)\nGPU / High-CPU Deployment (:5000)"]
        end

        subgraph StorageLayer ["Persistent Storage"]
            MUSIC_PVC["Music Library PVC (ReadWriteMany)"]
            BUFFER_PVC["Audio Lookahead Buffer PVC (ReadWriteOnce)"]
        end

        subgraph SecretsConfig ["Configuration & Vault"]
            SECRET["External Secrets Operator / Vault\n(GOOGLE_API_KEY, ANTHROPIC_API_KEY)"]
            CM["ConfigMap (clock_pattern, target_buffer, tz)"]
        end
    end

    INGRESS --> ICE_POD
    ORCH_POD --> LIQ_POD --> ICE_POD
    ORCH_POD --> VLLM_POD
    ORCH_POD --> TTS_POD
    ORCH_POD --> MUSIC_PVC
    ORCH_POD --> BUFFER_PVC
    CM & SECRET -.-> ORCH_POD
```

#### Kubernetes Manifest Details (from `k8s/`):
- **Namespace & RBAC** (`00-namespace.yaml`): Isolates resources under `ai-rj`.
- **ConfigMaps & Secrets** (`01-configmap.yaml`, `02-secret.example.yaml`): Stores station clocks, persona parameters, and encrypted API credentials.
- **Storage** (`03-pvc.yaml`): Mounts persistent volumes for music FLACs and the lookahead buffer cache.
- **Liquidsoap StatefulSet** (`05-liquidsoap.yaml`): Guarantees continuous audio loop with internal-only telnet port.
- **NetworkPolicy** (`07-networkpolicy.yaml`): Strict zero-trust rules ensuring only `orchestrator` can reach Liquidsoap telnet port `1234`.
- **Ingress** (`08-ingress.yaml`): Exposes Icecast HTTP stream on public port 80/443 with TLS termination.
- **Probe CronJob** (`09-probe-cronjob.yaml`): Automated heartbeat probe verifying stream availability and buffer health every 5 minutes.

---

## 8. Summary of Architectural Achievements

1. **Decoupled Agent Responsibilities**: `dj_agent`, `break_agent`, and `moderation_agent` keep prompts focused and predictable.
2. **Least-Privilege Security**: MCP tool filtering isolates the moderation pipeline from internal queue mutations.
3. **Zero-Hallucination Grounding**: RAG vector store and strict verification ensure on-air speech contains only verified facts.
4. **Broadcast-Grade Audio**: FFmpeg sidechain ducking and EBU R128 compliance deliver professional radio sound quality.
5. **Universal Portability**: Deployable via single-command `./airj` CLI on Windows, Linux, Docker, and enterprise Kubernetes.
