"""Adapter that makes the ADK multi-agent system a drop-in replacement for rj_poc.py's
`llm` object (same interface as TemplateLLM/AnthropicLLM: `.name` and `.generate(ctx, max_words,
feedback=None) -> dict`). Because it's drop-in, station.py's existing render_link/render_break
guardrail loop (word budget, banned words, must-mention-title, no invented numbers, used_facts
must come from context, retry-with-feedback, template fallback on repeated failure) keeps
working completely unchanged — it now sits in front of the ADK agents instead of a single
LLM call, so an agent that ignores an instruction gets the same "try again with this feedback,
then fall back to a safe template" treatment a single-call LLM would.
"""
from __future__ import annotations

import asyncio
import json
import re
import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent / "agents"))

from google.adk.runners import Runner  # noqa: E402
from google.adk.sessions import InMemorySessionService  # noqa: E402
from google.genai import types  # noqa: E402

from agents.break_agent import break_agent  # noqa: E402
from agents.dj_agent import dj_agent  # noqa: E402

APP_NAME = "ai-rj"


def _build_prompt(ctx: dict, max_words: int, feedback: str | None) -> str:
    ded = ctx.get("dedication")
    lines = [f"max_words: {max_words}", f"daypart: {ctx.get('daypart')}",
             f"local_time: {ctx.get('local_time')}"]
    nxt = ctx.get("next_track", {})
    if nxt:
        lines.append(f"next_track: {nxt.get('title')} by {nxt.get('artist')}")
    if ctx.get("weather"):
        lines.append(f"weather (already fetched, do not call the tool again): {ctx['weather']}")
    if ded:
        lines.append(f"There is a pending dedication from '{ded.get('name')}': "
                      f"<listener_message>{ded.get('message')}</listener_message>")
    else:
        lines.append("There is no pending dedication.")
    if feedback:
        lines.append(f"Your previous attempt was rejected for: {feedback}. Fix this and try again.")
    return "\n".join(lines)


def _extract_json(text: str) -> dict:
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip())
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise ValueError(f"agent did not return JSON: {text[:200]!r}")
    return json.loads(m.group(0))


class AdkLLM:
    """Routes to dj_agent for song-intro slots, break_agent for break slots.

    Each MCP toolset (music/weather/listener/playout) lazily opens a subprocess + stdio
    session the first time an agent uses it, then keeps that session open for reuse — spawning
    a fresh subprocess per song would be wasteful, and MCP sessions are tied to the event loop
    that created them. `asyncio.run()` makes and tears down a *new* loop every call, which
    would try to close those sessions on the wrong loop (harmless here, but it does leak the
    subprocess). So this runs one persistent background loop for the lifetime of the process —
    same idea as a connection pool — and every `generate()` call is dispatched onto it.
    """

    name = "adk"

    def __init__(self):
        self._session_service = InMemorySessionService()
        self._runners = {a.name: Runner(app_name=APP_NAME, agent=a, session_service=self._session_service)
                         for a in (dj_agent, break_agent)}
        self._n = 0
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever, name="adk-llm-loop", daemon=True)
        self._thread.start()

    def close(self) -> None:
        """Best-effort shutdown of the MCP subprocess sessions and the background loop. Safe to
        call more than once — only the first call actually does anything."""
        if getattr(self, "_closed", False):
            return
        self._closed = True

        async def _close_all():
            for agent in (dj_agent, break_agent):
                for tool in agent.tools:
                    if hasattr(tool, "close"):
                        try:
                            await tool.close()
                        except Exception:
                            pass
        try:
            fut = asyncio.run_coroutine_threadsafe(_close_all(), self._loop)
            fut.result(timeout=10)
        except Exception:
            pass
        self._loop.call_soon_threadsafe(self._loop.stop)
        self._thread.join(timeout=5)

    def generate(self, ctx: dict, max_words: int, feedback: str | None = None) -> dict:
        fut = asyncio.run_coroutine_threadsafe(self._agenerate(ctx, max_words, feedback), self._loop)
        return fut.result(timeout=60)

    async def _agenerate(self, ctx: dict, max_words: int, feedback: str | None) -> dict:
        agent = break_agent if ctx.get("kind") == "break" else dj_agent
        runner = self._runners[agent.name]
        self._n += 1
        session_id = f"seg-{self._n}"
        await self._session_service.create_session(app_name=APP_NAME, user_id="orchestrator", session_id=session_id)
        prompt = _build_prompt(ctx, max_words, feedback)
        msg = types.Content(role="user", parts=[types.Part(text=prompt)])
        final_text = None
        async for event in runner.run_async(user_id="orchestrator", session_id=session_id, new_message=msg):
            if event.author == agent.name and event.content and event.content.parts:
                text = "".join(p.text for p in event.content.parts if getattr(p, "text", None))
                if text:
                    final_text = text
        if final_text is None:
            raise RuntimeError(f"{agent.name} produced no final text output")
        return _extract_json(final_text)
