"""Backward-compatible facade over :mod:`agentic_framework`.

New projects should import from ``orchestrator.agentic_framework``. AI-RJ keeps this
module so older documentation, examples, and tests continue to work.
"""
try:
    from ...agentic_framework import (
        AgentSpec,
        GenericVectorStore,
        KnowledgeDoc,
        OutputGuardrail,
        ToolsetSpec,
        ValidationError,
        as_agent_tool,
        build_stdio_mcp_toolset,
        create_agent,
        create_mcp_server,
        run_stdio_transport,
        run_with_retry,
        tokenize,
    )
except ImportError:
    from agentic_framework import (
        AgentSpec,
        GenericVectorStore,
        KnowledgeDoc,
        OutputGuardrail,
        ToolsetSpec,
        ValidationError,
        as_agent_tool,
        build_stdio_mcp_toolset,
        create_agent,
        create_mcp_server,
        run_stdio_transport,
        run_with_retry,
        tokenize,
    )

__all__ = [
    "create_agent",
    "as_agent_tool",
    "AgentSpec",
    "create_mcp_server",
    "run_stdio_transport",
    "ToolsetSpec",
    "build_stdio_mcp_toolset",
    "GenericVectorStore",
    "KnowledgeDoc",
    "tokenize",
    "OutputGuardrail",
    "ValidationError",
    "run_with_retry",
]
