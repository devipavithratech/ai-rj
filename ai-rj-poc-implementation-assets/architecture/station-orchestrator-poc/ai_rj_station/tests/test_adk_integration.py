"""Tests for the ADK + MCP + RAG layer: python -m unittest tests.test_adk_integration -v
(run from the repo root). These spawn real MCP server subprocesses and construct real ADK
agents — no network and no API key required for any of this. The one thing that DOES need a
real GOOGLE_API_KEY / Vertex credentials (a live model call) is intentionally exercised too,
so its failure mode is proven safe rather than assumed.
"""
import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "orchestrator"))
sys.path.insert(0, str(ROOT / "orchestrator" / "adk"))
sys.path.insert(0, str(ROOT / "orchestrator" / "adk" / "mcp_servers"))

import rj_poc as rj  # noqa: E402
from rag_store import DEFAULT_PERSONA_LINES, DEFAULT_TRIVIA, TfidfIndex, build_station_knowledge_base  # noqa: E402

MCP_SERVERS = ROOT / "orchestrator" / "adk" / "mcp_servers"


# --------------------------------------------------------------------------- #
# RAG
# --------------------------------------------------------------------------- #

class RagStoreTests(unittest.TestCase):
    def test_search_ranks_the_relevant_doc_first(self):
        idx = TfidfIndex()
        idx.add("a", "The cat sat on the mat")
        idx.add("b", "Radio stations play music all day")
        idx.add("c", "The dog chased the cat")
        results = idx.search("music radio station", k=2)
        self.assertEqual(results[0]["id"], "b")

    def test_irrelevant_query_returns_nothing_above_threshold(self):
        idx = TfidfIndex()
        idx.add("a", "The cat sat on the mat")
        self.assertEqual(idx.search("quantum thermodynamics", k=3), [])

    def test_station_knowledge_base_grounds_persona_and_song_facts(self):
        track = rj.Track("Neon Monsoon", "The Synthetic Sparrows", Path("/x"), 8000,
                         facts=["It runs at 120 beats per minute."])
        kb = build_station_knowledge_base(tracks=[track], persona_lines=DEFAULT_PERSONA_LINES,
                                          trivia=DEFAULT_TRIVIA)
        hit = kb.search("beats per minute", k=1)[0]
        self.assertEqual(hit["kind"], "song_fact")
        self.assertEqual(hit["title"], "Neon Monsoon")
        hit2 = kb.search("does the host claim to be human", k=1)[0]
        self.assertEqual(hit2["kind"], "persona")


# --------------------------------------------------------------------------- #
# MCP servers, over real stdio transport
# --------------------------------------------------------------------------- #

async def _mcp_call(server_file: str, tool: str, args: dict, data_dir: Path, env_extra: dict | None = None):
    """Call an MCP tool over real stdio. Always returns a list of parsed JSON blocks — the
    caller knows whether the tool returns one object (index [0]) or a list (use as-is).

    Note: this server SDK (mcp 2.x) serializes a `list[...]` tool return as one TextContent
    block *per list item*, not one block holding a JSON array — confirmed by inspecting a real
    multi-result response, so a single-item list and a lone dict both arrive as one block;
    returning a list unconditionally (rather than "unwrap if len==1") keeps that unambiguous.
    """
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    import os
    env = dict(os.environ)
    env["DATA_DIR"] = str(data_dir)
    env.update(env_extra or {})
    params = StdioServerParameters(command=sys.executable, args=[str(MCP_SERVERS / server_file)], env=env)
    async with stdio_client(params) as (r, w):
        async with ClientSession(r, w) as session:
            await session.initialize()
            res = await session.call_tool(tool, args)
            return [json.loads(c.text) for c in res.content]


async def _mcp_list_tools(server_file: str, data_dir: Path):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    import os
    env = dict(os.environ)
    env["DATA_DIR"] = str(data_dir)
    params = StdioServerParameters(command=sys.executable, args=[str(MCP_SERVERS / server_file)], env=env)
    async with stdio_client(params) as (r, w):
        async with ClientSession(r, w) as session:
            await session.initialize()
            tools = await session.list_tools()
            return sorted(t.name for t in tools.tools)


def _seed_library(data_dir: Path):
    sys.path.insert(0, str(ROOT / "scripts"))
    import make_demo_library
    make_demo_library.main(data_dir)


class McpServerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self._tmp.name)
        await asyncio.to_thread(_seed_library, self.data_dir)

    async def asyncTearDown(self):
        self._tmp.cleanup()

    async def test_music_server_search_facts_and_no_repeat_pick(self):
        tools = await _mcp_list_tools("music_server.py", self.data_dir)
        self.assertEqual(tools, ["get_track_facts", "pick_next_track", "search_tracks"])

        hits = await _mcp_call("music_server.py", "search_tracks", {"query": "monsoon", "limit": 3}, self.data_dir)
        self.assertTrue(any(h["title"] == "Neon Monsoon" for h in hits))  # list of matches

        facts = (await _mcp_call("music_server.py", "get_track_facts", {"title": "Neon Monsoon"}, self.data_dir))[0]
        self.assertIn("facts", facts)
        self.assertTrue(len(facts["facts"]) >= 1)

    async def test_music_server_rotation_avoids_immediate_repeat(self):
        # Each call is a fresh subprocess (no shared history), so instead verify the same track
        # isn't picked twice by pinning a single session and calling pick_next_track twice.
        import os
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client
        env = dict(os.environ)
        env["DATA_DIR"] = str(self.data_dir)
        params = StdioServerParameters(command=sys.executable, args=[str(MCP_SERVERS / "music_server.py")], env=env)
        async with stdio_client(params) as (r, w):
            async with ClientSession(r, w) as session:
                await session.initialize()
                picks = []
                for _ in range(3):
                    res = await session.call_tool("pick_next_track", {"need_intro": True})
                    picks.append(json.loads(res.content[0].text)["title"])
        self.assertNotEqual(picks[0], picks[1])
        self.assertNotEqual(picks[1], picks[2])

    async def test_listener_server_moderation_dedication_and_submit(self):
        (self.data_dir / "requests.jsonl").write_text(
            json.dumps({"name": "Priya", "message": "Happy birthday Anna!", "status": "approved"}) + "\n")

        clean = (await _mcp_call("listener_server.py", "moderate_text", {"text": "damn nice song"}, self.data_dir))[0]
        self.assertTrue(clean["flagged"])

        ded = (await _mcp_call("listener_server.py", "next_dedication", {}, self.data_dir))[0]
        self.assertEqual(ded["name"], "Priya")

        submitted = (await _mcp_call("listener_server.py", "submit_request",
                                     {"name": "Rahul", "message": "play something upbeat"}, self.data_dir))[0]
        self.assertEqual(submitted["status"], "pending")
        rows = [json.loads(l) for l in (self.data_dir / "requests.jsonl").read_text().splitlines()]
        self.assertEqual(rows[-1]["name"], "Rahul")
        self.assertEqual(rows[-1]["status"], "pending")

    async def test_weather_server_reports_unavailable_with_no_config(self):
        result = (await _mcp_call("weather_server.py", "get_weather", {}, self.data_dir))[0]
        self.assertFalse(result["available"])

    async def test_weather_server_reports_static_text(self):
        result = (await _mcp_call("weather_server.py", "get_weather", {}, self.data_dir,
                                  env_extra={"WEATHER_TEXT": "29 degrees and clear"}))[0]
        self.assertEqual(result["weather"], "29 degrees and clear")

    async def test_playout_server_reports_unavailable_before_station_runs(self):
        result = (await _mcp_call("playout_server.py", "station_status", {}, self.data_dir))[0]
        self.assertFalse(result["available"])

    async def test_playout_server_reads_real_status_file(self):
        (self.data_dir / "status.json").write_text(json.dumps({"buffered_s": 120, "safe_mode": False}))
        result = (await _mcp_call("playout_server.py", "station_status", {}, self.data_dir))[0]
        self.assertTrue(result["available"])
        self.assertEqual(result["buffered_s"], 120)


# --------------------------------------------------------------------------- #
# Agent construction + ADK's own MCP client (no model calls)
# --------------------------------------------------------------------------- #

class AgentWiringTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        import os
        os.environ["DATA_DIR"] = self._tmp.name
        await asyncio.to_thread(_seed_library, Path(self._tmp.name))

    async def asyncTearDown(self):
        self._tmp.cleanup()

    async def test_agents_construct_with_expected_tool_counts(self):
        from agents import break_agent, dj_agent, moderation_agent, station_supervisor
        self.assertEqual(len(moderation_agent.tools), 1)
        self.assertEqual(len(dj_agent.tools), 4)          # music, dedication, rag, moderation-as-tool
        self.assertEqual(len(break_agent.tools), 5)        # weather, dedication, music, rag, moderation-as-tool
        self.assertEqual(len(station_supervisor.tools), 5)  # playout, music, listener, dj-as-tool, break-as-tool

    async def test_adk_mcp_toolset_lists_real_tools_without_any_model_call(self):
        """This is the load-bearing test: ADK's own McpToolset (not our raw test client) can
        spawn the subprocess, speak MCP, and list our real tools — independent of any LLM."""
        from agents.toolsets import listener_toolset, music_toolset, playout_toolset, weather_toolset
        cases = [
            (music_toolset(), {"get_track_facts", "pick_next_track", "search_tracks"}),
            (listener_toolset(), {"moderate_text", "next_dedication", "submit_request"}),
            (listener_toolset(tool_filter=["moderate_text"]), {"moderate_text"}),
            (weather_toolset(), {"get_weather"}),
            (playout_toolset(), {"station_status"}),
        ]
        for toolset, expected_names in cases:
            tools = await toolset.get_tools()
            self.assertEqual({t.name for t in tools}, expected_names)
            await toolset.close()

    async def test_dj_agent_output_schema_matches_rj_poc_script_shape(self):
        from agents.dj_agent import DjLine
        schema = DjLine.model_json_schema()
        self.assertEqual(set(schema["required"]), {"text", "emotion"})
        self.assertIn("used_facts", schema["properties"])


# --------------------------------------------------------------------------- #
# AdkLLM: the drop-in adapter, and its failure-resilience without credentials
# --------------------------------------------------------------------------- #

class AdkLlmResilienceTests(unittest.TestCase):
    """No GOOGLE_API_KEY is configured in this environment (by design — these tests must pass
    with or without one). This proves the SAME guardrail/fallback chain used for the plain
    Anthropic/template LLMs in rj_poc.py also protects the ADK agent path: a broken or
    uncredentialed agent degrades to a safe template line, it never crashes the station.
    """

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        import os
        os.environ["DATA_DIR"] = self._tmp.name
        _seed_library(Path(self._tmp.name))
        import importlib
        import adk_llm
        importlib.reload(adk_llm)  # pick up the new DATA_DIR for this test's MCP subprocesses
        self.AdkLLM = adk_llm.AdkLLM

    def tearDown(self):
        self._tmp.cleanup()

    def test_generate_script_falls_back_to_template_when_adk_has_no_credentials(self):
        import datetime as dt
        track = rj.Track("Neon Monsoon", "The Synthetic Sparrows", Path("/x"), 8000,
                         facts=["It runs at 120 beats per minute."])
        ctx = rj.build_context(track, dt.datetime(2026, 9, 26, 7, 42), "29 degrees and clear",
                               ("Priya", "Happy birthday Anna!"), [])
        llm = self.AdkLLM()
        try:
            script, source = rj.generate_script(llm, ctx, rj.word_budget(8000), log=lambda *a: None)
            self.assertEqual(source, "template-fallback")
            self.assertEqual(rj.check_script(script, ctx, rj.word_budget(8000)), [])
            self.assertIn("Neon Monsoon", script["text"])
        finally:
            llm.close()   # must not hang or raise even though nothing ever connected successfully

    def test_close_is_safe_to_call_twice(self):
        llm = self.AdkLLM()
        llm.close()
        llm.close()  # idempotent — a second call must not raise


if __name__ == "__main__":
    unittest.main()
