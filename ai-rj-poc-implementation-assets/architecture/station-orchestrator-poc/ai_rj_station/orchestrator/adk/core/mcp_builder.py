"""Compatibility imports for the reusable MCP framework."""
try:
    from ...agentic_framework.mcp import (
        MCPServer,
        ToolsetSpec,
        build_stdio_mcp_toolset,
        create_mcp_server,
        run_stdio_transport,
    )
except ImportError:
    from agentic_framework.mcp import (
        MCPServer,
        ToolsetSpec,
        build_stdio_mcp_toolset,
        create_mcp_server,
        run_stdio_transport,
    )

__all__ = [
    "MCPServer",
    "ToolsetSpec",
    "build_stdio_mcp_toolset",
    "create_mcp_server",
    "run_stdio_transport",
]
