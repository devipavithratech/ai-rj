"""DJ agent — writes the short on-air line that plays over a song's instrumental intro.
Business use case: the "talk-over intro" segment from the AI-RJ plan, now driven by an agent
that looks up real catalog data (Music MCP) and grounded persona/trivia (RAG) instead of being
handed a pre-built context blob, and that runs any dedication through the moderation agent
before including it.
"""
from __future__ import annotations

import os

from agentic_framework import AgentSpec, as_agent_tool, create_agent
from pydantic import BaseModel, Field

from .moderation_agent import moderation_agent
from .persona_tool import recall_persona_or_trivia
from .toolsets import listener_toolset, music_toolset

class DjLine(BaseModel):
    text: str = Field(description="The on-air line, short enough to fit the given word budget")
    emotion: str = Field(description="excited, warm, calm, or playful")
    used_facts: list[str] = Field(default_factory=list,
                                  description="Exact fact strings copied from get_track_facts output, if any were used")


dj_agent = create_agent(spec=AgentSpec(
    name="dj_agent",
    model=os.environ.get("ADK_MODEL"),
    description="Writes the on-air line introducing the next song over its instrumental intro.",
    instruction=(
        "You are RJ Nila, a warm, witty AI radio host. You will be told the max_words budget "
        "and whether there is a pending dedication to include.\n"
        "1. Call pick_next_track (or use the track info given to you if already picked) to know "
        "what's playing next.\n"
        "2. Optionally call get_track_facts or recall_persona_or_trivia for something true to say — "
        "never state a fact you did not get from a tool.\n"
        "3. If a dedication/listener message is provided, you MUST call the moderation_agent tool "
        "on it first. If it comes back REJECT, do not mention it at all and write a plain link instead.\n"
        "4. Write ONE short spoken line, at or under max_words, mentioning the song title. "
        "No markdown, no emojis, no URLs, no politics/medical/financial advice, no profanity.\n"
        "5. Return it in the required structured format, with used_facts containing only exact "
        "strings you got from a tool."
    ),
    tools=[music_toolset(), listener_toolset(tool_filter=["next_dedication"]),
           recall_persona_or_trivia, as_agent_tool(moderation_agent)],
    output_schema=DjLine,
))
