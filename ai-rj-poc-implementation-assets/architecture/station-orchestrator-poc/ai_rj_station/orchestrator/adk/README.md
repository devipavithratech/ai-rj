# AI-RJ multi-agent path: Google ADK + MCP + RAG

This adds a second script-writer backend alongside the original single-call LLM
(`rj_poc.generate_script`). It plugs into the **exact same orchestrator** — same look-ahead
buffer, same Liquidsoap/Icecast playout, same guardrails, same audio mixing pipeline. Only the
"decide what to say" step changes: instead of one LLM call with a hand-built context blob, it's
a small multi-agent system that looks up live data through MCP tools and grounds itself with a
RAG index, matching the architecture diagram discussed earlier in this project.

```
                 ┌───────────────────── station.py (unchanged) ─────────────────────┐
                 │  clock slot → selector → build_context → Renderer.link/brk       │
                 └───────────────────────────────┬───────────────────────────────────┘
                                                  │  llm.generate(ctx, max_words, feedback)
                                                  ▼
                                   AdkLLM  (drop-in replacement for TemplateLLM/AnthropicLLM)
                                                  │  runs ONE turn of the right agent
                        ┌─────────────────────────┼─────────────────────────┐
                        ▼                                                   ▼
                    dj_agent  (song-intro slots)                    break_agent  (break slots)
                        │  tools:                                          │  tools:
                        │   • Music MCP (search/facts/pick)                │   • Weather MCP
                        │   • Listener MCP (next_dedication)               │   • Listener MCP (next_dedication)
                        │   • RAG (persona/trivia)                         │   • Music MCP + RAG
                        │   • moderation_agent (as a tool)                 │   • moderation_agent (as a tool)
                        └───────────────────────────────────────────────────┘

  station_supervisor — a SEPARATE, conversational agent for a human producer/admin (not used by
  the automatic clock loop): "what's on air", "queue a shout-out for Priya", "draft a sample
  link" — calls playout/music/listener MCP tools directly, and dj_agent/break_agent as tools.
```

## Why MCP and RAG here, specifically

- **MCP** — the music library, listener requests/moderation, weather, and playout-status lookups
  are exposed as standardized tools (`orchestrator/adk/mcp_servers/`) instead of being hard-coded
  into a prompt. Any agent (dj_agent, break_agent, station_supervisor, or a future one) reuses
  the exact same tool contracts. `listener_toolset(tool_filter=["moderate_text"])` shows the
  least-privilege pattern in practice: moderation_agent gets *only* the moderation tool, not the
  ability to read or write the request queue.
- **RAG** (`orchestrator/adk/rag_store.py`) — a small TF-IDF index (no external embedding API,
  works offline) holding the persona bible and station trivia, so the agents retrieve grounded
  lines instead of inventing "facts" about the station. Song facts deliberately go through the
  **Music MCP tool** (`get_track_facts`), not the RAG index — they're structured, per-track data
  with an exact source, which a tool call fits better than an unstructured document.
- **Multi-agent** — two genuinely different business use cases, not multi-agent for its own sake:
  1. **Automatic on-air content** (`dj_agent`, `break_agent`) — invoked directly per clock slot.
  2. **Conversational station-ops assistant** (`station_supervisor`) — a new capability for a
     human producer, not present in the original orchestrator at all. It routes to `dj_agent`/
     `break_agent` as tools (agent-as-tool) to draft sample lines, and to `playout`/`listener`
     tools to report status or queue a request.
- **moderation_agent as an AgentTool** — dj_agent/break_agent call it explicitly before repeating
  any listener-sourced text, and it can only call `moderate_text` — it cannot read or write the
  queue itself. This is the "moderation agent" component from the architecture diagram.

## Defense in depth: the old guardrails still run

`AdkLLM` implements the exact same interface as the original `TemplateLLM`/`AnthropicLLM`
(`.name`, `.generate(ctx, max_words, feedback=None)`), so it drops straight into
`rj_poc.generate_script()` **unchanged**. That function's existing checks — word budget, banned
words, must mention the song title, no invented numbers, `used_facts` must actually come from
context, retry with feedback, then a safe template as a last resort — now sit in front of the
agents, not just a single LLM call. A structured `output_schema` (Pydantic) constrains each
agent's final reply shape; `rj_poc.check_script()` independently re-verifies the content. If an
agent hallucinates a number or forgets to mention the song, the same rejection-and-retry loop
that protected the original single-call LLM protects this one too.

## Running it

```bash
pip install -r orchestrator/requirements.txt   # now includes google-adk, mcp, pydantic, anyio
export GOOGLE_API_KEY=your_google_api_key_here...                      # https://ai.google.dev/gemini-api/docs/api-key
export LLM=adk
python orchestrator/station.py                 # or: docker compose up --build, with LLM=adk in .env
```

Nothing else changes — same `DATA_DIR`, same music library format, same Liquidsoap/Icecast setup
from the main README. Switch back with `LLM=auto` (or `template`/`anthropic`) any time; no data
migration needed.

### Try a single agent turn without the whole station running

```bash
python -c "
from orchestrator.adk.adk_llm import AdkLLM
llm = AdkLLM()
print(llm.generate({'kind':'break','daypart':'morning','local_time':'07:42',
                     'next_track':{'title':'Neon Monsoon','artist':'The Synthetic Sparrows','facts':[]},
                     'recent_rj_lines':[]}, max_words=30))
llm.close()
"
```

### Talk to the station supervisor directly

```bash
python -c "
import asyncio
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types
from orchestrator.adk.agents import station_supervisor

async def main():
    svc = InMemorySessionService()
    await svc.create_session(app_name='ai-rj', user_id='producer', session_id='s1')
    runner = Runner(app_name='ai-rj', agent=station_supervisor, session_service=svc)
    msg = types.Content(role='user', parts=[types.Part(text='What is on air right now, and is the buffer healthy?')])
    async for event in runner.run_async(user_id='producer', session_id='s1', new_message=msg):
        if event.content and event.content.parts:
            print(event.author, ':', ''.join(p.text for p in event.content.parts if p.text))

asyncio.run(main())
"
```

## What was actually tested (and what wasn't)

Everything below runs with **no `GOOGLE_API_KEY` required** — the only thing that genuinely
needs one is a live model call, and that boundary is exactly where testing stopped.

| Layer | Test | Result |
|---|---|---|
| RAG | TF-IDF ranking, grounding of persona + real per-track facts | 3/3 passed |
| MCP servers, real stdio subprocess | `music_server` search/facts/pick-with-rotation, `listener_server` moderate/dedication/submit, `weather_server` static + unavailable, `playout_server` reads a real `status.json` | 10/10 passed |
| ADK ↔ MCP wiring | ADK's own `McpToolset.get_tools()` (not a hand-rolled client) spawns each server and lists the right tool names, including a `tool_filter` narrowing to one tool | passed |
| Agent construction | `dj_agent`/`break_agent`/`moderation_agent`/`station_supervisor` build with the expected tool counts; `DjLine`/`BreakLine` schemas match `rj_poc`'s script shape | passed |
| Failure resilience | `AdkLLM` plugged into `rj_poc.generate_script()` **with no API key configured** — confirmed it fails cleanly 3 times, then falls back to the same safe template used elsewhere, and the result still passes every guardrail | passed |
| Resource cleanup | Fixed a real bug found during testing: calling `asyncio.run()` per turn tore down MCP subprocess sessions on the wrong event loop ("original event loop is closed" warnings). `AdkLLM` now runs one persistent background loop for its lifetime; `close()` (wired into `station.py`'s shutdown) tears it down once, cleanly, and is safe to call twice | passed |
| **Live model call** (an actual Gemini response through `dj_agent`/`break_agent`/`station_supervisor`) | **Not tested** — this sandbox has no `GOOGLE_API_KEY`. The attempt was made deliberately (not skipped) so its failure mode could be verified: it fails with a clean `ValueError: No API key was provided`, not a wiring crash, and that failure is exactly what the defense-in-depth fallback above was tested against | **Untested — verify on your machine with a real key** |
| `docker compose up --build` with `LLM=adk` | Not run (no Docker in this sandbox) | **Untested** |

Run `python -m unittest tests.test_adk_integration -v` from the repo root to reproduce all of
the above (takes about a minute — it spawns real subprocesses per test).

Note: running the *full* suite together (`python -m unittest discover -s tests`) can print a
benign `ResourceWarning: unclosed event loop` from the test runner during interpreter shutdown
— it shows up after all tests report `OK` and does not affect any result; `AdkLLM.close()` itself
is covered directly by `test_close_is_safe_to_call_twice` with warnings promoted to errors.

## Known limits / next steps

- `station_supervisor` is a new, separate entry point (see the "talk to the supervisor" example
  above) — it is not yet wired into a chat UI or the admin console. That's the natural next step
  once you're ready to expose it to a human producer.
- The Music MCP server's rotation history (no-repeat-artist/song) lives inside that one server
  process. Each `AdkLLM` instance talks to one long-lived server process, so history persists for
  the life of the station — but it's separate from `station.py`'s own `Selector`/`Store` history
  used for `plain` slots. Unifying them (one shared rotation history for every slot type) is a
  good follow-up if `LLM=adk` becomes the primary path rather than an alternative.
- `submit_request` (producer/listener-submitted dedications) queues to the same
  `requests.jsonl` the plain orchestrator reads — no separate moderation queue or UI exists yet
  for a human to actually approve/reject the "pending" rows it creates.
- No SSML/pronunciation lexicon in this path yet, same as the original — TTS still goes through
  `rj_poc`'s existing synthesis + voice FX + ducking pipeline unchanged.
