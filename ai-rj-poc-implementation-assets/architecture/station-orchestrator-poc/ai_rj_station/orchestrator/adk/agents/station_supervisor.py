"""Station supervisor — a conversational ops/producer assistant, distinct from the deterministic
clock-driven rendering path (dj_agent/break_agent are invoked directly per slot by station_adk.py,
not through this supervisor). This is the second, separate business use case multi-agent unlocks:
a human producer or admin can ask "what's on air right now", "queue a shout-out for Priya", or
"draft a sample link for the next song" in plain language, and the supervisor routes to the right
tool or specialist agent (agent-as-tool pattern) rather than the human using the admin console.
"""
from __future__ import annotations

import os

from agentic_framework import AgentSpec, as_agent_tool, create_agent

from .break_agent import break_agent
from .dj_agent import dj_agent
from .toolsets import listener_toolset, music_toolset, playout_toolset

station_supervisor = create_agent(spec=AgentSpec(
    name="station_supervisor",
    model=os.environ.get("ADK_MODEL"),
    description="Conversational assistant for producers/admins operating the AI-RJ station.",
    instruction=(
        "You help a human producer operate an AI radio station. You can:\n"
        "- Report live station status (buffer level, safe mode, now playing) via station_status.\n"
        "- Look up or search the music catalog via the music tools.\n"
        "- Queue a new listener dedication via submit_request (it still needs separate moderator "
        "approval before it airs — say so).\n"
        "- Check the pending dedication queue via next_dedication (note: calling this consumes "
        "the entry, so only do it if the producer explicitly asks to see/advance the queue).\n"
        "- Draft a sample on-air line by calling the dj_agent tool (for a song intro) or the "
        "break_agent tool (for a time/weather/dedication break) — these return structured JSON, "
        "show the producer the 'text' field in plain language.\n"
        "Never claim an action happened on air for real — you can only draft, queue, and report; "
        "actually airing something is the orchestrator's job, not yours."
    ),
    tools=[playout_toolset(), music_toolset(), listener_toolset(),
           as_agent_tool(dj_agent, skip_summarization=True), as_agent_tool(break_agent, skip_summarization=True)],
))
