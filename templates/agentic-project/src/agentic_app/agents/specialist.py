"""Example specialist agent for one business capability."""
from __future__ import annotations

from pydantic import BaseModel, Field

from agentic_framework import AgentSpec, create_agent

from ..tools.toolsets import example_toolset


class SpecialistAnswer(BaseModel):
    answer: str = Field(description="Concise answer for the user")
    source: str = Field(description="Tool or knowledge source used")


specialist_agent = create_agent(
    spec=AgentSpec(
        name="specialist_agent",
        description="Handles one narrow business workflow.",
        instruction=(
            "You solve one well-defined business task. Use the available tools for facts, "
            "answer concisely, and return the required structured JSON."
        ),
        tools=[example_toolset()],
        output_schema=SpecialistAnswer,
    )
)
