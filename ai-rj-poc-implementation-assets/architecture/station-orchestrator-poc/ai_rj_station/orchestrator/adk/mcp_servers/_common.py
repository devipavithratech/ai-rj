"""Shared setup for the AI-RJ MCP servers: resolve DATA_DIR, add the orchestrator package to
sys.path (these servers run as standalone subprocesses, spawned by ADK over stdio), and a
small helper to run each server's stdio loop.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

ADK_DIR = Path(__file__).resolve().parents[1]      # .../orchestrator/adk (rag_store.py)
ORCH_DIR = ADK_DIR.parent                           # .../orchestrator (rj_poc.py, library.py, weather.py)
for p in (ADK_DIR, ORCH_DIR):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

DATA_DIR = Path(os.environ.get("DATA_DIR", "/data"))

try:
    from mcp.server.mcpserver import MCPServer
except ImportError:
    from mcp.server.fastmcp import FastMCP as MCPServer


def run_stdio(server) -> None:
    import anyio
    anyio.run(server.run_stdio_async)
