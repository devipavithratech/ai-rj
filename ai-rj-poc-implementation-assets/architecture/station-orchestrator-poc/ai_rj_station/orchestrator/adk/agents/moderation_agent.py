"""Moderation agent — reviews any listener-sourced text before an on-air agent repeats it.
Exposed to dj_agent/break_agent as an AgentTool (agent-as-tool), not a sub_agent transfer:
the caller stays in control and gets a verdict back, rather than handing off the conversation.
"""
from __future__ import annotations

import os

from agentic_framework import AgentSpec, create_agent

from .toolsets import listener_toolset


moderation_agent = create_agent(spec=AgentSpec(
    name="moderation_agent",
    model=os.environ.get("ADK_MODEL"),
    description="Reviews listener-submitted text for banned words/topics before it can air.",
    instruction=(
        "You are a content-safety reviewer for a radio station. You will be given a piece of "
        "listener-submitted text. Call moderate_text on it. If flagged is true, respond with "
        "REJECT and the reason. If flagged is false, respond with APPROVE and the clean_text. "
        "Never add your own opinion about the content, never repeat a rejected message's exact "
        "wording back in your response beyond what moderate_text already returned."
    ),
    tools=[listener_toolset(tool_filter=["moderate_text"])],
))
