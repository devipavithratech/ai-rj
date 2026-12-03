"""Rundown builder (ENG-047): the next N items / next 30 minutes from the format clock + selector.

A dry run: clock and selector state are snapshotted and restored, so the real station is not
affected. Every link/break entry carries `info["next_track"]` (the song it introduces). The live
monitor's "next 30 min" timeline and script review read this.
"""
from __future__ import annotations

import copy
import logging
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta

from clock.format_clock import NON_TRACK_KINDS, Slot

log = logging.getLogger("rundown")

# Spoken kinds with an AC length (segments.spoken.LENGTH_RULES) use the middle of their range.
DEFAULT_DURATIONS = {"song": 210.0, "break": 30.0, "weather_time": 30.0, "news": 65.0, "trivia": 25.0,
                     "dedication": 22.0, "back_announce": 8.0, "disclosure": 10.0, "jingle": 5.0,
                     "station_id": 5.0, "promo": 20.0, "show": 300.0}


@dataclass
class RundownEntry:
    air_at: datetime
    kind: str
    title: str
    artist: str
    duration_s: float
    track_path: str | None = None
    clock_id: str | None = None
    slot_index: int | None = None
    info: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["air_at"] = self.air_at.isoformat(timespec="seconds")
        return d


def _pick(selector, need_intro: bool, air_at: datetime, category):
    try:
        return selector.pick(need_intro=need_intro, air_at=air_at, category=category)
    except TypeError:                          # legacy library.Selector
        return selector.pick(need_intro=need_intro)


def _record(selector, track, air_at: datetime) -> None:
    try:
        selector.record(track, air_at=air_at)
    except TypeError:
        selector.record(track)


def _next_slot(clock, at: datetime, conditions) -> Slot:
    if hasattr(clock, "next_slot"):
        return clock.next_slot(at, conditions)
    return Slot(clock.next(), {})            # legacy library.Clock


def build_rundown(clock, selector, start: datetime, *, minutes: float = 30, items: int | None = None,
                  est_durations: dict | None = None, conditions=None) -> list[RundownEntry]:
    """Plan entries from `start` until `minutes` have elapsed (or `items` entries exist).
    `conditions` is a dict or a callable(air_at) -> dict for the clock's conditional slots."""
    est = {**DEFAULT_DURATIONS, **(est_durations or {})}
    clock_state = clock.snapshot() if hasattr(clock, "snapshot") else None
    sel_state = selector.snapshot() if hasattr(selector, "snapshot") else None
    if clock_state is None:
        clock = copy.deepcopy(clock)
    if sel_state is None:
        selector = copy.deepcopy(selector)
    end = start + timedelta(minutes=minutes)
    out: list[RundownEntry] = []
    t = start

    def add(kind, title, artist, dur, slot, track=None, info=None):
        nonlocal t
        dur = max(1.0, float(dur))
        out.append(RundownEntry(t, kind, title, artist, round(dur, 1), str(track.path) if track else None,
                                slot.clock_id, slot.index, info or {}))
        t += timedelta(seconds=dur)

    try:
        for _ in range(1000):                  # hard stop against a misconfigured clock
            if t >= end or (items is not None and len(out) >= items):
                break
            cond = conditions(t) if callable(conditions) else conditions
            slot = _next_slot(clock, t, cond)
            kind, p = slot.kind, slot.params
            if kind == "show":
                add("show", p.get("program") or "Show segment", "RJ", p.get("duration_s", est["show"]), slot,
                    info={"program": p.get("program")})
                continue
            needs_track = bool(p.get("track", kind not in NON_TRACK_KINDS))
            if not needs_track:
                add(kind, str(p.get("id") or kind.replace("_", " ").title()), "Station", est.get(kind, 10.0),
                    slot, info=dict(p))
                continue
            track = _pick(selector, kind == "link", t, p.get("category"))
            _record(selector, track, t)
            song_s = getattr(track, "duration_s", 0.0) or est["song"]
            nxt = {"next_track": {"title": track.title, "artist": track.artist}}
            if kind == "link":
                add("link", track.title, track.artist, song_s, slot, track, {**nxt, **p})
            elif kind == "plain":
                add("plain", track.title, track.artist, song_s, slot, track, dict(p))
            else:                               # spoken segment, then the song it introduces
                add(kind, f"RJ {kind.replace('_', ' ')}", "RJ", est.get(kind, 30.0), slot, info={**nxt, **p})
                if items is None or len(out) < items:
                    add("plain", track.title, track.artist, song_s, slot, track, dict(p))
    finally:
        if clock_state is not None:
            clock.restore(clock_state)
        if sel_state is not None:
            selector.restore(sel_state)
    return out
