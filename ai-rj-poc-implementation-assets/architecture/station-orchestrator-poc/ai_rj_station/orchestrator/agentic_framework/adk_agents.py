"""ADK agent construction helpers shared by agentic applications."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any, Sequence, Type

from google.adk.agents import Agent
from google.adk.tools.agent_tool import AgentTool
from pydantic import BaseModel

DEFAULT_MODEL = os.environ.get("ADK_MODEL", "gemini-flash-latest")


@dataclass(frozen=True)
class AgentSpec:
    """Declarative configuration for one specialized ADK agent."""

    name: str
    instruction: str
    description: str | None = None
    tools: Sequence[Any] = field(default_factory=tuple)
    output_schema: Type[BaseModel] | None = None
    model: str | None = None


def create_agent(
    name: str | None = None,
    instruction: str | None = None,
    tools: Sequence[Any] | None = None,
    output_schema: Type[BaseModel] | None = None,
    description: str | None = None,
    model: str | None = None,
    spec: AgentSpec | None = None,
) -> Agent:
    """Create a standardized Google ADK agent.

    Callers can either pass an ``AgentSpec`` or the individual keyword fields. The
    loose keyword form keeps older AI-RJ code and tests source-compatible.
    """
    if spec is not None:
        name = spec.name
        instruction = spec.instruction
        tools = spec.tools
        output_schema = spec.output_schema
        description = spec.description
        model = spec.model
    if not name:
        raise ValueError("Agent name is required.")
    if not instruction:
        raise ValueError(f"Instruction is required for agent '{name}'.")

    kwargs: dict[str, Any] = {
        "name": name,
        "model": model or DEFAULT_MODEL,
        "description": description or f"Specialized agent: {name}",
        "instruction": instruction,
        "tools": list(tools or []),
    }
    if output_schema is not None:
        kwargs["output_schema"] = output_schema
    return Agent(**kwargs)


def as_agent_tool(agent: Agent, skip_summarization: bool = True) -> AgentTool:
    """Expose an agent as a tool that a supervisor or peer agent can call."""
    return AgentTool(agent, skip_summarization=skip_summarization)
