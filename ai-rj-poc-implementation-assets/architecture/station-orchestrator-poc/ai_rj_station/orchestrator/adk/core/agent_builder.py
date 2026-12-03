"""Compatibility imports for the reusable agentic framework."""
try:
    from ...agentic_framework.adk_agents import AgentSpec, as_agent_tool, create_agent
except ImportError:
    from agentic_framework.adk_agents import AgentSpec, as_agent_tool, create_agent

__all__ = ["AgentSpec", "create_agent", "as_agent_tool"]
