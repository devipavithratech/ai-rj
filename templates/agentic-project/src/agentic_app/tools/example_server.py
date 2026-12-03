"""Example MCP server with one domain tool."""
from __future__ import annotations

from agentic_framework import create_mcp_server, run_stdio_transport

server = create_mcp_server("example-domain")


@server.tool()
def lookup_policy(query: str) -> dict:
    """Return a deterministic example fact for the requested policy query."""
    return {"query": query, "answer": "Replace this with a real domain lookup."}


if __name__ == "__main__":
    run_stdio_transport(server)
