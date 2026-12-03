"""RAG tool: retrieves grounded persona/style/trivia lines for agents to cite, instead of
letting the model invent "facts" about the station itself. Plain function -> ADK auto-wraps
it as a FunctionTool when passed in an Agent's `tools=[...]` list (same pattern as the
`google_search` tool in the ADK quickstart).
"""
from __future__ import annotations

from rag_store import DEFAULT_PERSONA_LINES, DEFAULT_TRIVIA, build_station_knowledge_base

_kb = build_station_knowledge_base(persona_lines=DEFAULT_PERSONA_LINES, trivia=DEFAULT_TRIVIA)


def recall_persona_or_trivia(query: str) -> list[dict]:
    """Retrieve grounded persona/style guidance or station trivia relevant to a query.
    Use this for "how should I sound" or "any station trivia to mention" — not for song facts
    (use the music tools' get_track_facts for those).

    Args:
        query: what you need guidance or trivia about
    """
    return _kb.search(query, k=3)
