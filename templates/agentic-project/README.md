# Reusable AI Agentic Project Template

This starter layout is the domain-neutral shape extracted from the AI-RJ project.
Use it for projects that need a layered ADK + MCP + RAG application without bringing
along radio, audio, Liquidsoap, or Icecast code.

## Layers

```text
agentic-project/
  pyproject.toml
  configs/
    local.env.example
  src/
    agentic_app/
      app.py                 # application entry point
      domain/                # business objects and use cases
      agents/                # ADK agents and supervisor composition
      tools/                 # MCP servers and toolset factories
      knowledge/             # RAG indexes and domain knowledge loading
      infrastructure/        # config, logging, persistence, external APIs
  tests/
```

## Principles

- Keep prompts, tool contracts, and domain services separate.
- Put reusable agent primitives in a framework package, not inside one product agent.
- Let MCP tools be the boundary between agents and business systems.
- Keep deterministic fallbacks behind every model-dependent workflow.
- Test RAG, tool wiring, and fallback behavior without requiring a live API key.

## Framework Source

AI-RJ now keeps the reusable Python framework at:

```text
ai-rj-poc-implementation-assets/architecture/station-orchestrator-poc/ai_rj_station/orchestrator/agentic_framework/
```

New projects can vendor that package or publish it internally as a shared dependency.
