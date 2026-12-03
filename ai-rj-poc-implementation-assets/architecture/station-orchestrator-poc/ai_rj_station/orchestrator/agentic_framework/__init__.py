"""Reusable framework primitives for agentic Python applications.

This package is intentionally domain-neutral. AI-RJ imports these helpers from its
radio-specific ADK layer, and another agentic project can copy this package without
bringing along station scheduling, audio, or streaming concerns.
"""
from .adk_agents import DEFAULT_MODEL, AgentSpec, as_agent_tool, create_agent
from .guardrails import OutputGuardrail, ValidationError, run_with_retry
from .mcp import MCPServer, ToolsetSpec, build_stdio_mcp_toolset, create_mcp_server, run_stdio_transport
from .rag import GenericVectorStore, KnowledgeDoc, tokenize
from .settings import AgenticAppSettings, env_bool, env_float, env_int, env_str

__all__ = [
    "DEFAULT_MODEL",
    "AgentSpec",
    "create_agent",
    "as_agent_tool",
    "MCPServer",
    "ToolsetSpec",
    "create_mcp_server",
    "run_stdio_transport",
    "build_stdio_mcp_toolset",
    "GenericVectorStore",
    "KnowledgeDoc",
    "tokenize",
    "OutputGuardrail",
    "ValidationError",
    "run_with_retry",
    "AgenticAppSettings",
    "env_bool",
    "env_float",
    "env_int",
    "env_str",
]
