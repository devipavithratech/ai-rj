"""Builds the McpToolset objects that connect ADK agents to the AI-RJ MCP servers.

Each MCP server is a separate OS process, spawned over stdio when an agent first needs its
tools. This is the standardized-connection point from the architecture diagram: agents don't
call library.py/weather.py/RequestFile directly — they go through these tool contracts, so a
second agent (or a future third-party agent) can reuse the exact same tools.
"""
from __future__ import annotations

import os
from pathlib import Path

from agentic_framework import ToolsetSpec, build_stdio_mcp_toolset

_SERVERS_DIR = Path(__file__).resolve().parent.parent / "mcp_servers"


def _toolset(server_file: str, tool_filter: list[str] | None = None, timeout: float = 10.0):
    env = {"DATA_DIR": os.environ.get("DATA_DIR", "/data")}
    return build_stdio_mcp_toolset(
        ToolsetSpec(
            server_file=server_file,
            servers_dir=_SERVERS_DIR,
            tool_filter=tool_filter,
            timeout=timeout,
            env=env,
        )
    )


def music_toolset() -> McpToolset:
    return _toolset("music_server.py")


def listener_toolset(tool_filter: list[str] | None = None) -> McpToolset:
    """tool_filter lets a caller expose only a subset, e.g. moderation_agent only gets
    `moderate_text` — it has no business reading or writing the request queue itself."""
    return _toolset("listener_server.py", tool_filter=tool_filter)


def weather_toolset() -> McpToolset:
    return _toolset("weather_server.py")


def playout_toolset() -> McpToolset:
    return _toolset("playout_server.py")
