"""Third-party distribution (ENG-095, API side): station playlists (/listen.pls, /listen.m3u,
/listen.xspf) and directory metadata (GET /api/station -> "directory"), built from content/station.yaml.

Directories such as TuneIn, radio-browser.info or Icecast's YP list want absolute stream URLs plus a
name/description/genre/language/logo. Optional station.yaml keys (all have defaults):

    description: "..."        genre: "Various"       language: "en"    country: "IN"
    website: "https://..."    logo: "/icon.svg"      tags: [ai, music]
    bitrate_kbps: 128

Stream URLs come from STREAM_MP3_URL / STREAM_AAC_URL / STREAM_HLS_URL; relative ones are made
absolute with PUBLIC_URL (or the request's own scheme + host when PUBLIC_URL is unset).
tools/distribution.py is the offline kit (radio-browser payload, checklist, files) built from the same
station.yaml keys; the API keeps its own small generators so the served playlists follow the running
API's STREAM_*_URL settings."""
from __future__ import annotations

import logging
from xml.sax.saxutils import escape

log = logging.getLogger("api.distribution")


def absolute(url: str | None, base: str) -> str | None:
    if not url:
        return None
    if url.startswith(("http://", "https://")):
        return url
    return base.rstrip("/") + "/" + url.lstrip("/")


def directory(cfg: dict, settings, base: str) -> dict:
    """Directory metadata for 3rd-party listings (and the player's share/media-session data). An optional
    `directory:` block in station.yaml overrides the top-level keys (same rule as tools/distribution.py)."""
    name = cfg.get("name") or "AI-RJ Radio"
    cfg = {**cfg, **(cfg.get("directory") if isinstance(cfg.get("directory"), dict) else {})}
    streams = []
    for fmt, url, mime in (("mp3", settings.stream_mp3, "audio/mpeg"), ("aac", settings.stream_aac, "audio/aac"),
                           ("hls", settings.stream_hls, "application/vnd.apple.mpegurl")):
        u = absolute(url, base)
        if u:
            streams.append({"format": fmt, "url": u, "mime": mime,
                            "bitrate_kbps": cfg.get("bitrate_kbps", 128) if fmt == "mp3" else None})
    tags = cfg.get("tags") or ["ai radio", "music"]
    return {
        "name": name,
        "description": cfg.get("description") or cfg.get("disclosure_line") or f"{name}: AI-hosted radio.",
        "genre": cfg.get("genre") or "Various",
        "language": cfg.get("language") or (cfg.get("languages") or ["en"])[0] if not isinstance(cfg.get("languages"), str)
        else cfg["languages"].split(",")[0].strip(),
        "country": cfg.get("country"),
        "frequency": cfg.get("frequency"),
        "website": cfg.get("homepage") or cfg.get("website") or base.rstrip("/") + "/",
        "logo": absolute(cfg.get("logo") or "/icon.svg", base),
        "tags": [str(t) for t in tags][:20] if isinstance(tags, list) else [str(tags)],
        "ai_hosted": True,
        "streams": streams,
        "playlists": {k: base.rstrip("/") + f"/listen.{k}" for k in ("pls", "m3u", "xspf")},
    }


def _playable(d: dict) -> list[dict]:
    """Icecast streams first (every player understands them); HLS only in M3U/XSPF consumers that
    follow it."""
    return [s for s in d["streams"] if s["format"] != "hls"] or d["streams"]


def pls(d: dict) -> str:
    lines = ["[playlist]"]
    items = _playable(d)
    for i, s in enumerate(items, 1):
        lines += [f"File{i}={s['url']}", f"Title{i}={d['name']} ({s['format'].upper()})", f"Length{i}=-1"]
    lines += [f"NumberOfEntries={len(items)}", "Version=2"]
    return "\n".join(lines) + "\n"


def m3u(d: dict) -> str:
    lines = ["#EXTM3U"]
    for s in _playable(d):
        lines += [f"#EXTINF:-1,{d['name']} ({s['format'].upper()})", s["url"]]
    return "\n".join(lines) + "\n"


def xspf(d: dict) -> str:
    tracks = "".join(
        f"<track><location>{escape(s['url'])}</location><title>{escape(d['name'])} ({s['format'].upper()})</title>"
        f"<annotation>{escape(d['description'])}</annotation><image>{escape(d['logo'] or '')}</image></track>"
        for s in _playable(d))
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<playlist version="1" xmlns="http://xspf.org/ns/0/">'
            f"<title>{escape(d['name'])}</title><info>{escape(d['website'])}</info>"
            f"<trackList>{tracks}</trackList></playlist>\n")


GENERATORS = {"pls": (pls, "audio/x-scpls"), "m3u": (m3u, "audio/x-mpegurl"), "xspf": (xspf, "application/xspf+xml")}


def generator(fmt: str):
    """(render(directory) -> text, media type)."""
    return GENERATORS[fmt]
