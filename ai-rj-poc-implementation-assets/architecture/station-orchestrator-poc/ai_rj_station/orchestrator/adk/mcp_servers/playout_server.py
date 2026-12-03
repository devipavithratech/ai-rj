#!/usr/bin/env python3
"""Playout & station-ops MCP server — business use case: let an agent check the station's own
health (buffer level, safe mode) before deciding what to say, e.g. a break agent can mention
"we'll be right back" logic, or an ops-facing agent can answer "is the station healthy right
now" using the same status.json the human admin console reads. This does NOT expose a raw
"push arbitrary audio to air" tool — that stays inside the orchestrator's own trusted code path
(see the Section 7 trust-ladder note below), matching least-privilege tool scoping.

Run standalone for testing: python3 playout_server.py
"""
import json
import warnings

warnings.filterwarnings("ignore")

from _common import DATA_DIR, MCPServer, run_stdio  # noqa: E402

mcp = MCPServer("ai-rj-playout")


@mcp.tool()
def station_status() -> dict:
    """Get the station's current on-air status: buffered seconds, safe mode, now playing,
    and recent errors — the same data the human admin console reads from status.json.
    """
    path = DATA_DIR / "status.json"
    if not path.exists():
        return {"available": False}
    try:
        data = json.loads(path.read_text())
    except (json.JSONDecodeError, OSError) as e:
        return {"available": False, "error": str(e)}
    return {"available": True, "buffered_s": data.get("buffered_s"), "safe_mode": data.get("safe_mode"),
            "now_playing": data.get("now_playing"), "errors": data.get("errors"),
            "aired_total": data.get("aired_total")}


if __name__ == "__main__":
    run_stdio(mcp)
