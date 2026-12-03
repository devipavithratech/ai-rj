# Arffy AI Multi-Agent Boilerplate Architecture Guide

This document defines how **Arffy AI-RJ** serves as the canonical, reusable architectural boilerplate for upcoming enterprise AI multi-agentic projects across the Arffy product ecosystem (such as **HRMS**, **HMS**, **FOWMS**, and **HRSAAS**).

---

## 1. Architectural Philosophy

Modern enterprise AI systems must move beyond single-prompt chatbots into **deterministic, tool-grounded, multi-agent systems**. 

The Arffy Boilerplate provides:
1. **Separation of Concerns**: Specialized agents handle single tasks rather than packing all rules into one prompt.
2. **Standardized Tool Fabric (MCP)**: All data access (databases, APIs, runtime state) occurs via Model Context Protocol (MCP) servers over JSON-RPC stdio.
3. **Zero-Hallucination Grounding (RAG)**: Zero-dependency TF-IDF cosine-similarity vector store grounds all agent speech in verified facts.
4. **Least-Privilege Security**: Tool filtering ensures sub-agents (e.g., moderation, calculation) receive only the minimum necessary permissions.
5. **Defense-in-Depth Guardrails**: Output schemas, word limits, banned token filters, citation checks, and deterministic fallbacks guarantee that failures never crash the production pipeline.
6. **Unified Developer & DevOps Lifecycle**: The `./airj` CLI standardizes `clean`, `build`, `start`, `run`, `stop`, `status`, `test`, and `deploy` across Windows, Linux, and macOS.

```mermaid
flowchart TB
    subgraph ClientLayer ["Client & Operations Tier"]
        CLI["./airj Unified CLI (airj / airj.ps1 / airj.cmd)"]
        WEB["Frontend / Web UI Client"]
        SUPERVISOR["Conversational Supervisor Agent\n(Producer / Admin Operations)"]
    end

    subgraph AgentLayer ["Google ADK Multi-Agent Tier (adk/core/)"]
        ORCH["Core Scheduler / Event Loop"]
        AGENT_A["Specialist Agent A (e.g., dj_agent / leave_agent)"]
        AGENT_B["Specialist Agent B (e.g., break_agent / benefits_agent)"]
        MOD_AGENT["Security & Moderation Agent (Least-Privilege)"]
    end

    subgraph ToolFabric ["Model Context Protocol (MCP) Server Fabric"]
        MCP_DATA["Domain Data MCP Server (Catalog / DB)"]
        MCP_EXT["External API MCP Server (Weather / Slack / Email)"]
        MCP_OPS["Playout / Task Telemetry MCP Server"]
    end

    subgraph GroundingTier ["Grounding & Knowledge Tier (adk/core/rag_engine.py)"]
        RAG["GenericVectorStore (TF-IDF + Cosine Similarity)\nPersona, Policies & Verified Trivia"]
    end

    subgraph GuardrailTier ["Defense-in-Depth & Playout Tier (adk/core/guardrails.py)"]
        GUARD["OutputGuardrail (Word budget, banned tokens, citations)"]
        RETRY["run_with_retry (3 attempts with feedback + safe fallback)"]
        ENGINE["Playout / Delivery Engine (FFmpeg / Liquidsoap / Icecast)"]
    end

    CLI --> ORCH
    WEB --> ENGINE
    SUPERVISOR -.->|AgentTool| AGENT_A
    SUPERVISOR -.->|AgentTool| AGENT_B

    ORCH --> AGENT_A & AGENT_B
    AGENT_A --> MOD_AGENT
    AGENT_B --> MOD_AGENT

    AGENT_A --> MCP_DATA
    AGENT_B --> MCP_EXT
    SUPERVISOR --> MCP_OPS

    AGENT_A & AGENT_B --> RAG

    AGENT_A & AGENT_B --> GUARD --> RETRY --> ENGINE
```

---

## 2. The 4-Tier Multi-Agent Boilerplate Stack

### Tier 1: Agent Layer (`orchestrator/adk/core/agent_builder.py`)
Agents are defined using the Google Agent Development Kit (`google.adk.agents.Agent`) and structured output schemas (`pydantic.BaseModel`).

```python
from pydantic import BaseModel, Field
from orchestrator.adk.core import create_agent, as_agent_tool

class TicketSummary(BaseModel):
    ticket_id: str
    action_required: str
    urgency: str = Field(description="low, medium, high, critical")
    approved_facts: list[str] = Field(default_factory=list)

support_agent = create_agent(
    name="support_agent",
    instruction="Analyze customer tickets, extract key issues, and cite company policy.",
    tools=[kb_tool, crm_tool],
    output_schema=TicketSummary,
)
```

### Tier 2: Tool Fabric Layer (`orchestrator/adk/core/mcp_builder.py`)
Tools are implemented as isolated MCP servers communicating over stdio JSON-RPC. Agents never make direct SQL queries or socket connections.

```python
from orchestrator.adk.core import create_mcp_server, run_stdio_transport

mcp = create_mcp_server("hrms-leave-service")

@mcp.tool()
def get_employee_leave_balance(emp_id: str) -> dict:
    """Check remaining annual and sick leave balance for an employee."""
    # Isolated DB query logic here
    return {"emp_id": emp_id, "annual_days": 18, "sick_days": 6}

if __name__ == "__main__":
    run_stdio_transport(mcp)
```

### Tier 3: Grounding & RAG Layer (`orchestrator/adk/core/rag_engine.py`)
A domain-agnostic, zero-dependency TF-IDF cosine similarity store eliminates external embedding API dependencies and guarantees sub-millisecond retrieval:

```python
from orchestrator.adk.core import GenericVectorStore

# 1. Initialize store
kb = GenericVectorStore()

# 2. Ingest domain documents
kb.add("leave_pol_01", "Employees are entitled to 24 paid vacation days annually.", category="leave")
kb.add("health_ins_02", "Health claims must be submitted within 30 days of treatment.", category="insurance")

# 3. Retrieve facts at runtime
matches = kb.search("vacation days", k=2, min_score=0.05)
for match in matches:
    print(f"Fact [{match['id']}]: {match['text']} (Score: {match['score']})")
```

### Tier 4: Defense-in-Depth Guardrails (`orchestrator/adk/core/guardrails.py`)
Even the best models occasionally hallucinate numbers or violate constraints. The guardrail layer catches issues before content enters the delivery pipeline:

```python
from orchestrator.adk.core import OutputGuardrail, run_with_retry

guard = OutputGuardrail(
    max_words=30,
    banned_words=["confidential", "internal_only", "password"],
    required_substrings=["employee"]
)

def safe_fallback(*args, **kwargs):
    return "Thank you for your inquiry. Your request has been queued for review."

final_output = run_with_retry(
    generate_fn=my_agent_turn,
    validator=guard,
    max_retries=3,
    fallback_fn=safe_fallback
)
```

---

## 3. How to Clone This Boilerplate for a New Product

When starting a new Arffy multi-agent project (e.g., `arffy-hrms-agent`):

### Step 1: Copy Core Modules
Copy `orchestrator/adk/core/` to your project's agent package:
```text
your-product/
├── adk/
│   ├── core/                      # Reusable boilerplate core (copy directly)
│   │   ├── __init__.py
│   │   ├── agent_builder.py
│   │   ├── mcp_builder.py
│   │   ├── rag_engine.py
│   │   └── guardrails.py
│   ├── agents/                    # Your product's specialized agents
│   └── mcp_servers/               # Your product's domain MCP servers
```

### Step 2: Adopt the Unified CLI
Copy `airj`, `airj.ps1`, `airj.cmd`, and `scripts/` to your repository root, renaming the prefix to match your product (e.g., `./hrms` or `./fowms`).

### Step 3: Configure Environment
Copy `configs/local.env.example` to `configs/local.env` and select your model engine (`LLM=adk`, `LLM=anthropic`, or `LLM=template`).

---

## 4. Summary of Boilerplate Benefits

| Requirement | Traditional AI Project | Arffy Multi-Agent Boilerplate |
|---|---|---|
| **Agent Communication** | Monolithic prompt | Specialized agents with Pydantic schemas |
| **Tool Integration** | Hardcoded API calls | Standardized MCP JSON-RPC stdio servers |
| **Fact Grounding** | Prompts hoping model remembers | TF-IDF RAG vector index with citation validation |
| **Security** | Full permissions to all tools | Least-privilege tool filters per sub-agent |
| **Failure Mode** | Unhandled crash or blank output | 3-turn retry loop with feedback + safe fallback |
| **Developer Onboarding** | Undocumented custom scripts | Standardized `./airj` CLI (`clean`, `build`, `test`, `start`) |
