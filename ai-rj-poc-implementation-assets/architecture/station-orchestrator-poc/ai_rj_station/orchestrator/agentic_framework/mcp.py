"""MCP server and ADK toolset helpers."""
from __future__ import annotations

import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

try:
    from mcp.server.fastmcp import FastMCP

    MCPServer = FastMCP
except ImportError:
    class MCPServer:
        """Tiny fallback used by unit tests when the MCP SDK is absent."""

        def __init__(self, name: str):
            self.name = name
            self._tools = {}

        def tool(self, **kwargs):
            def decorator(fn):
                self._tools[fn.__name__] = fn
                return fn

            return decorator

        def run(self, transport="stdio"):
            return None


@dataclass(frozen=True)
class ToolsetSpec:
    """Configuration for exposing one MCP server to ADK as a toolset."""

    server_file: str
    servers_dir: Path
    tool_filter: list[str] | None = None
    timeout: float = 10.0
    env: dict[str, str] = field(default_factory=dict)


def create_mcp_server(name: str) -> MCPServer:
    return MCPServer(name)


def run_stdio_transport(server: Any) -> None:
    server.run(transport="stdio")


def build_stdio_mcp_toolset(spec: ToolsetSpec):
    """Create a Google ADK ``McpToolset`` for a Python stdio MCP server."""
    from google.adk.tools.mcp_tool.mcp_session_manager import StdioConnectionParams
    from google.adk.tools.mcp_tool.mcp_toolset import McpToolset
    from mcp import StdioServerParameters

    env = dict(os.environ)
    env.update(spec.env)
    env.setdefault("DATA_DIR", os.environ.get("DATA_DIR", "/data"))
    params = StdioConnectionParams(
        server_params=StdioServerParameters(
            command=sys.executable,
            args=[str(spec.servers_dir / spec.server_file)],
            env=env,
        ),
        timeout=spec.timeout,
    )
    return McpToolset(connection_params=params, tool_filter=spec.tool_filter)
