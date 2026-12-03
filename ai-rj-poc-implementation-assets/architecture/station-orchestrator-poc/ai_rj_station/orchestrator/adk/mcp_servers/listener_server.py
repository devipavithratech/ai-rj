#!/usr/bin/env python3
"""Listener engagement & moderation MCP server — business use cases:
  1. Dedications/requests: pull the next moderator-approved listener message for the RJ to read.
  2. Producer-submitted requests: let a producer (or a future public API) submit a request that
     lands in the moderation queue rather than airing unchecked.
  3. Reusable moderation: a `moderate_text` tool any agent can call before repeating listener
     text on air — this is the "untrusted input" guardrail from the orchestrator, exposed as a
     standardized tool instead of being copy-pasted into every agent's prompt logic.

Run standalone for testing: python3 listener_server.py
"""
import json
import warnings

warnings.filterwarnings("ignore")

from _common import DATA_DIR, MCPServer, run_stdio  # noqa: E402

import rj_poc as rj  # noqa: E402
from library import RequestFile  # noqa: E402

mcp = MCPServer("ai-rj-listener")
_requests = RequestFile(DATA_DIR / "requests.jsonl")


@mcp.tool()
def moderate_text(text: str) -> dict:
    """Check a piece of listener-submitted text for banned words/topics before it can be
    repeated on air. Always call this on any listener text before including it in a script.

    Args:
        text: the raw listener-submitted text to check
    """
    clean = rj.sanitize_listener_text(text)
    flagged = bool(rj.BANNED.search(clean))
    return {"clean_text": clean, "flagged": flagged,
            "reason": "matched a banned word/topic" if flagged else None}


@mcp.tool()
def next_dedication() -> dict:
    """Get the next moderator-approved listener dedication/request, if any. Returns null fields
    if the queue is empty. The message is re-checked for banned content before being returned.
    """
    result = _requests.next_approved()
    if not result:
        return {"name": None, "message": None}
    name, message = result
    return {"name": name, "message": message}


@mcp.tool()
def submit_request(name: str, message: str) -> dict:
    """Submit a new listener request/dedication. It is NOT aired automatically — it's queued
    with status "pending" until a moderator (human or a moderation pass) approves it.

    Args:
        name: the listener's display name
        message: the dedication or request message
    """
    row = {"name": rj.sanitize_listener_text(name, 30),
           "message": rj.sanitize_listener_text(message), "status": "pending"}
    path = _requests.path
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")
    return {"queued": True, **row}


if __name__ == "__main__":
    run_stdio(mcp)
