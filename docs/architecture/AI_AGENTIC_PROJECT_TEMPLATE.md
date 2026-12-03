# AI Agentic Project Template

This repo now separates reusable agentic primitives from AI-RJ-specific radio logic.

## Reusable Framework

The reusable framework package is:

```text
ai-rj-poc-implementation-assets/architecture/station-orchestrator-poc/ai_rj_station/orchestrator/agentic_framework/
```

It contains:

- `adk_agents.py`: ADK agent factory, declarative `AgentSpec`, agent-as-tool helper.
- `mcp.py`: MCP server factory, stdio transport runner, ADK `McpToolset` builder.
- `rag.py`: dependency-free TF-IDF vector store for small grounded knowledge bases.
- `guardrails.py`: reusable output validation and retry/fallback helper.
- `settings.py`: shared environment parsing and app settings.

The older `orchestrator/adk/core/` package now re-exports these helpers for backward
compatibility.

## Starter Template

A concrete starter project lives at:

```text
templates/agentic-project/
```

It shows the recommended layering:

- `agents/`: supervisors and specialist agents.
- `tools/`: MCP servers and ADK toolset factories.
- `knowledge/`: RAG indexes and loaders.
- `domain/`: business use cases and entities.
- `infrastructure/`: persistence, config, and external APIs.

## AI-RJ Layering After Cleanup

AI-RJ now keeps product-specific code in the ADK agent modules:

- `orchestrator/adk/agents/`: radio prompts, schemas, and supervisor composition.
- `orchestrator/adk/mcp_servers/`: station MCP contracts.
- `orchestrator/station.py`: deterministic scheduling, buffering, rendering, and playout.
- `orchestrator/agentic_framework/`: portable framework code for other projects.
