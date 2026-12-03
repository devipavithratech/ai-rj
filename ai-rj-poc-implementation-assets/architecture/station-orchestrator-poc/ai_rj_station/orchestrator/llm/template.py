"""Offline script writer for every segment kind. It is the last line of the failure ladder, so every
line it produces must pass the guardrails on its own: it only uses strings that are in the context."""
from __future__ import annotations

import rj_poc as rj

GREETINGS = {"morning": "Good morning", "afternoon": "Hey there", "evening": "Good evening",
             "night": "Hello night owls"}


def _song(t: dict | None) -> str:
    return f"{t['title']} by {t['artist']}" if t else ""


def _fit(options: list[tuple[str, list[str]]], max_words: int) -> dict:
    for text, used in options:
        if rj.wc(text) <= max_words:
            return {"text": text, "emotion": "warm", "pace": "normal", "pauses_after_ms": [], "used_facts": used}
    text, used = options[-1]
    return {"text": text, "emotion": "warm", "pace": "normal", "pauses_after_ms": [], "used_facts": used}


TAMIL_KINDS = ("program_intro", "program_talk", "program_link", "program_outro")


def _tamil(kind: str, ctx: dict, station: str, prev: dict | None) -> list[tuple[str, list[str]]]:
    """Spoken-Tamil template lines for a Tamil / Tanglish program (AIRJ-132): Tamil script, no digits, only
    names from the context (program, station, the song that just played)."""
    prog = (ctx.get("program") or {}).get("name") or station or "நம்ம நிகழ்ச்சி"
    if kind == "program_link":
        o = []
        if prev:
            o.append((f"இப்போ கேட்டது {prev['title']}. நீங்க கேட்டுக்கிட்டு இருக்கிறது {prog}. "
                      f"அடுத்த பாட்டு இதோ வருது.", []))
        return o + [(f"நீங்க கேட்டுக்கிட்டு இருக்கிறது {prog}. எங்க கூடவே இருங்க, அடுத்த பாட்டு இதோ வருது.", []),
                    (f"இது {prog}. அடுத்த பாட்டு இதோ.", [])]
    if kind == "program_outro":
        tail = f" {station} கூடவே இருங்க." if station else ""
        return [(f"இன்னைக்கு {prog} இதோட நிறைவடையுது. கேட்டதுக்கு ரொம்ப நன்றி.{tail}", []),
                (f"{prog} இதோட முடியுது. ரொம்ப நன்றி.", [])]
    return [(f"வணக்கம்! {prog} நிகழ்ச்சிக்கு உங்களை அன்போட வரவேற்கிறோம். இந்த நேரத்தை எங்க கூட "
             f"செலவிடுறதுக்கு நன்றி. இதோ முதல் பாட்டு.", []),
            (f"வணக்கம்! இது {prog}. இதோ முதல் பாட்டு.", [])]


class StationTemplateLLM(rj.TemplateLLM):
    name = "template"

    def generate(self, ctx, max_words, feedback=None) -> dict:
        out = self._write(ctx, max_words, feedback)
        if ctx.get("emotion"):                    # the program's emotion (Script editor), not always "warm"
            out = {**out, "emotion": ctx["emotion"]}
        return out

    def _write(self, ctx, max_words, feedback=None) -> dict:
        kind = ctx.get("kind", "link")
        if kind == "show_block":
            kind = {"back_announce": "back_announce", "listener_corner": "dedication", "local_info": "weather_time",
                    "sponsor": "promo", "trivia": "trivia", "tease": "tease"}.get((ctx.get("block") or {}).get("id"), "topic")
        if kind in ("link", "break") and ctx.get("next_track"):
            return super().generate(ctx, max_words, feedback)
        hi = GREETINGS.get(ctx.get("daypart"), "Hello")
        station = (ctx.get("station") or {}).get("name", "")
        nxt, prev = ctx.get("next_track"), ctx.get("prev_track")
        tease = f" Coming up, {_song(nxt)}." if nxt else ""
        short_tease = f" Next, {nxt['title']}." if nxt else ""
        o: list[tuple[str, list[str]]] = []
        if kind == "weather_time":
            wx = f" It's {ctx['weather']}." if ctx.get("weather") else ""
            o += [(f"{hi}! It's {ctx['local_time']}.{wx}{tease}", []), (f"It's {ctx['local_time']}.{wx}{short_tease}", []),
                  (f"It's {ctx['local_time']}.{short_tease}", [])]
        elif kind == "back_announce" and prev:
            fact = (prev.get("facts") or [None])[0]
            if fact:
                o.append((f"That was {_song(prev)}. {fact}{tease}", [fact]))
            o += [(f"That was {_song(prev)}.{tease}", []), (f"That was {prev['title']}.{short_tease}", []),
                  (f"That was {prev['title']}.", [])]
        elif kind == "news" and ctx.get("news"):
            lines = [f"According to {n['source']}, {n['headline'].rstrip('.')}." for n in ctx["news"]]
            for k in range(len(lines), 0, -1):
                o.append(("Here's the news. " + " ".join(lines[:k]), []))
        elif kind == "trivia" and ctx.get("trivia"):
            facts = ctx["trivia"]
            o += [(f"Here's something to know. {facts[0]}{tease}", [facts[0]]), (f"Did you know? {facts[0]}", [facts[0]])]
        elif kind == "dedication" and ctx.get("dedication"):
            d = ctx["dedication"]
            o += [(f"A shout-out to {d['name']}: {rj._end(d['message'])}{tease}", []),
                  (f"A shout-out to {d['name']}: {rj._end(d['message'])}", []), (f"A shout-out to {d['name']}.", [])]
        elif kind == "promo" and ctx.get("promo"):
            o.append((ctx["promo"]["text"], []))
        elif kind == "disclosure" and ctx.get("disclosure_line"):
            o.append((ctx["disclosure_line"], []))
        elif kind == "station_id" and station:
            o += [(f"You're listening to {station}.{short_tease}", []), (f"This is {station}.", [])]
        elif kind == "tease" and nxt:
            o += [(f"Stay with us. Coming up, {_song(nxt)}.", []), (f"Coming up, {nxt['title']}.", [])]
        elif kind in TAMIL_KINDS and str(ctx.get("language_style") or "").lower() in ("tamil", "tanglish"):
            o += _tamil(kind, ctx, station, prev)       # AIRJ-132: the Tamil voice must not read English
        elif kind == "program_link":
            prog = (ctx.get("program") or {}).get("name") or station or "the show"
            if prev:
                o.append((f"That was {_song(prev)}. You're listening to {prog}. Another song is coming up.", []))
            o += [(f"You're listening to {prog}. Stay with us, another song is coming up.", [])]
        elif kind == "program_outro":
            prog = (ctx.get("program") or {}).get("name") or station or "the show"
            o += [(f"That's all from {prog} for now. Thank you for listening. Stay with {station or 'us'}.", [])]
        elif kind in ("program_talk", "program_intro"):
            prog = (ctx.get("program") or {}).get("name") or station or "the show"
            o += [(f"{hi}! Welcome to {prog}. It's {ctx.get('local_time', '')}. Thank you for spending this time "
                   f"with us. Stay with us, a song is coming up next.", []),
                  (f"{hi}! Welcome to {prog}. A song is coming up next.", [])]
        elif kind == "topic" and ctx.get("topic"):
            o += [(f"{hi}! Today we're talking about {ctx['topic'].rstrip('.').lower()}. Send us your thoughts, "
                   f"and we'll read some out later.{tease}", []),
                  (f"Today we're talking about {ctx['topic'].rstrip('.').lower()}.", [])]
        # generic, always-safe ending
        if nxt:
            o += [(f"{hi}! Coming up, {_song(nxt)}.", []), (f"Coming up, {nxt['title']}.", []), (nxt["title"] + ".", [])]
        must = ctx.get("must_mention") or []
        o.append((" ".join(m.rstrip(".") + "." for m in must) or (f"This is {station}." if station else "Stay tuned."), []))
        return _fit(o, max_words)
