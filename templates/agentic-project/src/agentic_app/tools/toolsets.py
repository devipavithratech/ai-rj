"""ADK toolset factories for local MCP servers."""
from __future__ import annotations

from pathlib import Path

from agentic_framework import ToolsetSpec, build_stdio_mcp_toolset

_SERVERS_DIR = Path(__file__).resolve().parent


def example_toolset():
    return build_stdio_mcp_toolset(
        ToolsetSpec(server_file="example_server.py", servers_dir=_SERVERS_DIR)
    )
