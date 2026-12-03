"""Context Builder (ENG-025): the only facts a script may use. Builds the ctx dict described in
rj_poc.build_context, extended with prev_track, structured weather, news, trivia, program/persona,
must_mention (what the line has to say) and allowed_facts (every fact string it may quote)."""
from __future__ import annotations

import datetime as dt

import rj_poc as rj


def _track(t) -> dict | None:
    if t is None:
        return None
    return {"title": t.title, "artist": t.artist, "mood": t.mood, "facts": list(t.facts), "language": t.language}


def build(kind: str, *, air_at: dt.datetime, next_track=None, prev_track=None, weather=None, news=None,
          trivia=None, dedication=None, recent_lines=(), station: dict | None = None, program=None,
          persona_name: str | None = None, extra: dict | None = None) -> dict:
    """`weather` is a weather.Weather (or None); `news`/`trivia` are lists already chosen for this
    segment; `dedication` is (name, message). Never raises on missing optional sources."""
    if next_track is not None:
        ctx = rj.build_context(next_track, air_at, None, dedication, list(recent_lines))
    else:
        ctx = {"daypart": rj.daypart(air_at), "local_time": air_at.strftime("%H:%M"),
               "recent_rj_lines": list(recent_lines)[-5:]}
        if dedication:
            ctx["dedication"] = {"name": rj.sanitize_listener_text(dedication[0], 30),
                                 "message": rj.sanitize_listener_text(dedication[1])}
    ctx.update({"kind": kind, "date": air_at.strftime("%Y-%m-%d"), "weekday": air_at.strftime("%A")})
    if station:
        ctx["station"] = {"name": station.get("name"), "frequency": station.get("frequency")}
    if program is not None:
        ctx["program"] = {"id": program.id, "name": program.name}
    if persona_name:
        ctx["persona_name"] = persona_name
    if prev_track is not None:
        ctx["prev_track"] = _track(prev_track)
    if weather is not None:
        try:
            text, info = weather.get(), getattr(weather, "get_info", lambda: None)()
        except Exception:
            text, info = None, None
        if text:
            ctx["weather"] = text
        if info:
            ctx["weather_info"] = info
    if news:
        ctx["news"] = list(news)
    if trivia:
        ctx["trivia"] = list(trivia)
    if extra:
        ctx.update(extra)

    must = []
    if kind in ("link", "break", "tease") and ctx.get("next_track"):
        must.append(ctx["next_track"]["title"])
    if kind == "back_announce" and ctx.get("prev_track"):
        must.append(ctx["prev_track"]["title"])
    if kind == "dedication" and ctx.get("dedication"):
        must.append(ctx["dedication"]["name"])
    if kind == "station_id" and ctx.get("station", {}).get("name"):
        must.append(ctx["station"]["name"])
    if kind == "show_block":
        block = (ctx.get("block") or {}).get("id")
        if block == "back_announce" and ctx.get("prev_track"):
            must.append(ctx["prev_track"]["title"])
        if block == "tease" and ctx.get("next_track"):
            must.append(ctx["next_track"]["title"])
    ctx["must_mention"] = must

    allowed = []
    for key in ("next_track", "prev_track"):
        allowed += (ctx.get(key) or {}).get("facts", [])
    allowed += ctx.get("trivia", [])
    allowed += [n["headline"] for n in ctx.get("news", [])]
    allowed += [n["summary"] for n in ctx.get("news", []) if n.get("summary")]
    ctx["allowed_facts"] = allowed
    return ctx
