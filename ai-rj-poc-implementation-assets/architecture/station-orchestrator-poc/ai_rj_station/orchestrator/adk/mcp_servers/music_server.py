#!/usr/bin/env python3
"""Music & facts MCP server — business use case: let any agent look up the live catalog and
grounded song facts instead of the agent guessing, and let the DJ agent pick the next track
through the same selection rules the plain orchestrator uses (no artist/song repeats).

Run standalone for testing: python3 music_server.py
Run under ADK: spawned over stdio via StdioConnectionParams (see agents/dj_agent.py).
"""
import warnings
warnings.filterwarnings("ignore")

from _common import DATA_DIR, MCPServer, run_stdio  # noqa: E402

from library import Selector, scan_library  # noqa: E402
from rag_store import build_station_knowledge_base  # noqa: E402

mcp = MCPServer("ai-rj-music")

_music_dir = DATA_DIR / "music"
_tracks = scan_library(_music_dir) if _music_dir.exists() else []
_selector = Selector(_tracks)
_kb = build_station_knowledge_base(tracks=_tracks)


def _reload_if_changed():
    """Cheap freshness check so a long-lived server picks up newly added tracks."""
    global _tracks, _kb
    fresh = scan_library(_music_dir) if _music_dir.exists() else []
    if {t.path for t in fresh} != {t.path for t in _tracks}:
        _tracks = fresh
        _selector.set_tracks(_tracks)
        _kb = build_station_knowledge_base(tracks=_tracks)


@mcp.tool()
def search_tracks(query: str, limit: int = 5) -> list[dict]:
    """Search the music catalog by title, artist, or topic (e.g. "upbeat", "rain").

    Args:
        query: free-text search — title, artist name, mood, or topic
        limit: max number of results
    """
    _reload_if_changed()
    q = query.lower()
    direct = [t for t in _tracks if q in t.title.lower() or q in t.artist.lower()]
    by_fact = {r["title"] for r in _kb.search(query, k=limit) if r.get("kind") == "song_fact"}
    seen, out = set(), []
    for t in direct + [t for t in _tracks if t.title in by_fact]:
        if t.title in seen:
            continue
        seen.add(t.title)
        out.append({"title": t.title, "artist": t.artist, "intro_ms": t.intro_ms})
        if len(out) >= limit:
            break
    return out


@mcp.tool()
def get_track_facts(title: str) -> dict:
    """Get the verified facts for a specific track, by exact or partial title match.
    Only use facts returned here when talking about a song on air — never invent facts.

    Args:
        title: the track title (partial match allowed)
    """
    _reload_if_changed()
    for t in _tracks:
        if title.lower() in t.title.lower():
            return {"title": t.title, "artist": t.artist, "intro_ms": t.intro_ms,
                    "language": t.language, "mood": t.mood, "facts": t.facts}
    return {"error": f"no track matching {title!r}"}


@mcp.tool()
def pick_next_track(need_intro: bool = False) -> dict:
    """Pick the next track to air, following the station's rotation rules (no repeat of the
    same song within a few plays, no back-to-back same artist). Recording the pick here means
    the next call won't repeat it too soon.

    Args:
        need_intro: true if the track needs a usable instrumental intro to talk over
    """
    _reload_if_changed()
    if not _tracks:
        return {"error": "music library is empty"}
    track = _selector.pick(need_intro=need_intro)
    _selector.record(track)
    return {"title": track.title, "artist": track.artist, "intro_ms": track.intro_ms,
            "language": track.language, "mood": track.mood, "facts": track.facts,
            "path": str(track.path)}


if __name__ == "__main__":
    run_stdio(mcp)
