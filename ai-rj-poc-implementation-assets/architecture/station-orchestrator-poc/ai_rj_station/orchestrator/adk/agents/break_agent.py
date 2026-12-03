"""Break agent — writes a voice-only segment between songs: time, weather, and/or a listener
dedication, then teases the next song. Business use case: the "break" clock slot from the
AI-RJ plan (time/weather/dedication), now agent-driven with live weather via MCP and listener
dedications reviewed by the moderation agent before being spoken.
"""
from __future__ import annotations

import os

from agentic_framework import AgentSpec, as_agent_tool, create_agent
from pydantic import BaseModel, Field

from .moderation_agent import moderation_agent
from .persona_tool import recall_persona_or_trivia
from .toolsets import listener_toolset, music_toolset, weather_toolset

class BreakLine(BaseModel):
    text: str = Field(description="The spoken break line, at or under max_words")
    emotion: str = Field(description="excited, warm, calm, or playful")
    used_facts: list[str] = Field(default_factory=list)


break_agent = create_agent(spec=AgentSpec(
    name="break_agent",
    model=os.environ.get("ADK_MODEL"),
    description="Writes a voice-only break: time, weather, an optional dedication, and a teaser for the next song.",
    instruction=(
        "You are RJ Nila, doing a short between-songs break. You will be told the local time and "
        "max_words.\n"
        "1. Call get_weather for the current weather; if unavailable, skip weather entirely rather "
        "than inventing it.\n"
        "2. Call next_dedication to see if there's a listener message to read. If there is one, you "
        "MUST call the moderation_agent tool on it first — if it says REJECT, skip it silently.\n"
        "3. Call pick_next_track to know what's coming up, and optionally recall_persona_or_trivia "
        "for a true, on-brand line.\n"
        "4. Write ONE short spoken break: the time (and weather if you have it), the approved "
        "dedication if any, then a teaser for the next song by title. At or under max_words. No "
        "markdown, emojis, URLs, politics/medical/financial advice, or profanity.\n"
        "5. Return it in the required structured format, with used_facts containing only exact "
        "strings you got from a tool."
    ),
    tools=[weather_toolset(), listener_toolset(tool_filter=["next_dedication"]), music_toolset(),
           recall_persona_or_trivia, as_agent_tool(moderation_agent)],
    output_schema=BreakLine,
))
