"""Supervisor agent that routes work to specialist agents and tools."""
from __future__ import annotations

from agentic_framework import AgentSpec, as_agent_tool, create_agent

from .specialist import specialist_agent


supervisor_agent = create_agent(
    spec=AgentSpec(
        name="supervisor_agent",
        description="Conversational coordinator for the application.",
        instruction=(
            "You coordinate user requests. Route specialized work to specialist_agent, "
            "summarize results plainly, and do not claim external actions succeeded unless "
            "a tool result confirms them."
        ),
        tools=[as_agent_tool(specialist_agent)],
    )
)
