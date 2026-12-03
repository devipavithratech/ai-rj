"""Automatic AI-RJ takeover when the human RJ is unavailable (AIRJ-127).

A small state machine, scoped to the program slot on air:

    HUMAN_LIVE --(RJ missing)--> SUSPECT --(still missing)--> AI_TAKEOVER --(RJ back)--> HANDBACK --> HUMAN_LIVE

- HUMAN_LIVE:  listeners hear the human RJ (mirror flow: the live stream relayed; harbor: the studio input).
- SUSPECT:     a trigger fired; it must hold for TAKEOVER_SILENCE_S (unreachable / silent) before the AI takes
               over. The "no RJ" triggers already include their own wait, so they take over at once.
- AI_TAKEOVER: listeners hear our station: a pre-rendered bridge line, then the program's own flow (songs,
               links from its script, an outro near the end).
- HANDBACK:    the RJ is back; we finish the item on air (TAKEOVER_HANDBACK=boundary) and then hand back.

Triggers: the live stream / input is unreachable or silent for TAKEOVER_SILENCE_S; no RJ talk for
MIRROR_SONGS_ONLY_MAX_S; no RJ within TAKEOVER_START_GRACE_MIN of the program's start; the console's
"Emergency: hand over to AI" button. The slot end is a hard stop: everything resets for the next program.

Operator actions override the automation until the slot ends: a manual Live stream / On air press, and
"Hand back now". "Keep AI until end" ignores the RJ's return. The state is a plain dict so the orchestrator
can persist it (settings `takeover_state`) and restore it after a restart.

Pure Python, no I/O: the orchestrator feeds `Signals` every tick and acts on the returned events and on
`desired_source()` ("live" | "onair", the existing listener_source switch)."""
from __future__ import annotations

import os
from dataclasses import asdict, dataclass, field, fields

HUMAN_LIVE, SUSPECT, AI_TAKEOVER, HANDBACK = "HUMAN_LIVE", "SUSPECT", "AI_TAKEOVER", "HANDBACK"
AI_STATES = (AI_TAKEOVER, HANDBACK)

REASONS = {
    "unreachable": "the live stream / RJ input is unreachable",
    "silent": "the live stream / RJ input is silent",
    "no_rj": "no RJ talk on the live stream for a long time",
    "no_rj_at_start": "no RJ since the program started",
    "emergency": "emergency hand-over from the console",
}
NO_WAIT = ("no_rj", "no_rj_at_start")          # these triggers already waited (songs-only / start grace)


def _flag(env, name: str, default: str) -> bool:
    return str(env.get(name, default)).strip().lower() in ("1", "true", "yes", "on")


@dataclass
class TakeoverConfig:
    enabled: bool = True                # TAKEOVER_ENABLED: automatic triggers (the console buttons always work)
    silence_s: float = 20.0             # TAKEOVER_SILENCE_S: unreachable / silent this long -> AI takes over
    start_grace_min: float = 10.0       # TAKEOVER_START_GRACE_MIN: no RJ this long after the start -> AI
    songs_only_max_s: float = 1800.0    # MIRROR_SONGS_ONLY_MAX_S: no RJ talk this long -> AI (0 = off)
    handback: str = "boundary"          # TAKEOVER_HANDBACK: boundary (finish our item) | immediate

    @classmethod
    def from_env(cls, env=None) -> "TakeoverConfig":
        env = os.environ if env is None else env
        handback = str(env.get("TAKEOVER_HANDBACK", "boundary")).strip().lower()
        return cls(enabled=_flag(env, "TAKEOVER_ENABLED", "true"),
                   silence_s=float(env.get("TAKEOVER_SILENCE_S", "20") or 20),
                   start_grace_min=float(env.get("TAKEOVER_START_GRACE_MIN", "10") or 10),
                   songs_only_max_s=float(env.get("MIRROR_SONGS_ONLY_MAX_S", "1800") or 0),
                   handback=handback if handback in ("boundary", "immediate") else "boundary")


@dataclass
class Signals:
    """One tick's view of the human RJ."""
    reachable: bool = True              # the live stream / input answers
    silent: bool = False                # ... but carries silence (Liquidsoap blank detection)
    rj_talking: bool = False            # the RJ is talking right now
    last_rj_at: float | None = None     # last time the RJ was heard (any slot); None = not known
    at_boundary: bool = True            # nothing of ours is mid-item (boundary handback can happen now)


@dataclass
class TakeoverState:
    state: str = HUMAN_LIVE
    reason: str | None = None           # why the AI took over (REASONS key)
    since: float | None = None          # when `state` began (epoch seconds)
    started_at: float | None = None     # when the current takeover began
    auto: bool = True                   # False: started by a person (emergency button)
    keep_ai: bool = False               # "Keep AI until end": ignore the RJ's return
    manual_source: str | None = None    # operator override for this slot: "live" | "onair"
    slot: str | None = None             # program slot key ("<program>@<start>")
    slot_start: float | None = None
    slot_end: float | None = None
    program: str | None = None          # program name, for the console banner
    rj_seen_at: float | None = None     # last RJ heard in this slot
    bridge_pending: bool = False        # play the bridge line now (cleared by the orchestrator)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict | None) -> "TakeoverState":
        names = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in (d or {}).items() if k in names})


@dataclass
class Takeover:
    cfg: TakeoverConfig = field(default_factory=TakeoverConfig)
    st: TakeoverState = field(default_factory=TakeoverState)

    # ---- what the station should do ---------------------------------------------------- #

    def desired_source(self) -> str:
        """listener_source for the switch: the operator's choice, else onair while the AI holds the slot."""
        if self.st.manual_source in ("live", "onair"):
            return self.st.manual_source
        return "onair" if self.st.state in AI_STATES else "live"

    @property
    def active(self) -> bool:
        return self.st.state in AI_STATES

    # ---- per-tick update ------------------------------------------------------------- #

    def enter_slot(self, slot: str | None, now: float, *, start: float | None = None, end: float | None = None,
                   program: str | None = None) -> list[tuple[str, dict]]:
        """A new program slot: a takeover ends with the old slot (hard stop) and everything resets."""
        if slot == self.st.slot:
            return []
        events = []
        if self.st.state in AI_STATES:
            events.append(("takeover.end", self._details(reason="program ended", by="schedule")))
        self.st = TakeoverState(state=HUMAN_LIVE, since=now, slot=slot, slot_start=start, slot_end=end,
                                program=program)
        return events

    def step(self, sig: Signals, now: float) -> list[tuple[str, dict]]:
        """Advance on this tick's signals; returns the transitions as (audit action, details)."""
        st = self.st
        if sig.rj_talking and sig.reachable and not sig.silent:
            st.rj_seen_at = now
        if st.manual_source:                        # the operator decides until the slot ends
            return []
        missing = self._missing(sig, now)
        if st.state == HUMAN_LIVE:
            if missing and self.cfg.enabled:
                st.state, st.reason, st.since = SUSPECT, missing, now
            return []
        if st.state == SUSPECT:
            if not missing or not self.cfg.enabled:
                st.state, st.reason, st.since = HUMAN_LIVE, None, now
                return []
            st.reason = missing
            if missing in NO_WAIT or now - (st.since or now) >= self.cfg.silence_s:
                return self._start(missing, now, auto=True)
            return []
        back = self._returned(sig, missing)
        if st.state == AI_TAKEOVER:
            if back and not st.keep_ai:
                if self.cfg.handback == "immediate" or sig.at_boundary:
                    return self._handback(now, by="rj returned")
                st.state, st.since = HANDBACK, now
            return []
        if st.state == HANDBACK:
            if not back or st.keep_ai:              # the RJ went again (or keep AI was pressed)
                st.state, st.since = AI_TAKEOVER, now
                return []
            if sig.at_boundary:
                return self._handback(now, by="rj returned")
        return []

    # ---- console actions ------------------------------------------------------------- #

    def emergency(self, now: float, actor: str = "console") -> list[tuple[str, dict]]:
        """Emergency: hand over to AI now; held until "Hand back now" or the slot end."""
        self.st.manual_source = None
        if self.st.state in AI_STATES:
            self.st.keep_ai = True
            return []
        events = self._start("emergency", now, auto=False, actor=actor)
        self.st.keep_ai = True
        return events

    def handback_now(self, now: float, actor: str = "console") -> list[tuple[str, dict]]:
        """Hand back to the RJ now; automation stays off for the rest of the slot (no instant re-takeover)."""
        events = self._handback(now, by=actor) if self.st.state in AI_STATES else []
        self.st.manual_source = "live"
        return events

    def keep_until_end(self, actor: str = "console") -> list[tuple[str, dict]]:
        if self.st.state not in AI_STATES:
            return []
        self.st.keep_ai = True
        if self.st.state == HANDBACK:
            self.st.state = AI_TAKEOVER
        return [("takeover.keep", self._details(by=actor))]

    def manual(self, source: str, now: float, actor: str = "console") -> list[tuple[str, dict]]:
        """A Live stream / On air press: overrides the automation until the slot ends."""
        if source not in ("live", "onair"):
            raise ValueError(source)
        was_ai = self.st.state in AI_STATES
        self.st.manual_source = source
        if source == "live" and was_ai:
            self.st.state, self.st.since, self.st.keep_ai = HUMAN_LIVE, now, False
        elif source == "onair" and not was_ai:
            self.st.state, self.st.since, self.st.reason, self.st.started_at = AI_TAKEOVER, now, None, now
            self.st.auto = False
        return [("takeover.manual", self._details(source=source, by=actor))]

    # ---- helpers ------------------------------------------------------------------- #

    def _missing(self, sig: Signals, now: float) -> str | None:
        """Which trigger holds right now, or None while the RJ looks present."""
        if not sig.reachable:
            return "unreachable"
        if sig.silent:
            return "silent"
        st, cfg = self.st, self.cfg
        if st.rj_seen_at is None and st.slot_start is not None and cfg.start_grace_min > 0 \
                and now - st.slot_start >= cfg.start_grace_min * 60:
            return "no_rj_at_start"
        last = max(x for x in (sig.last_rj_at, st.rj_seen_at, -1.0) if x is not None)
        if cfg.songs_only_max_s > 0 and last >= 0 and now - last >= cfg.songs_only_max_s:
            return "no_rj"
        return None

    def _returned(self, sig: Signals, missing: str | None) -> bool:
        """The RJ is back: heard after the takeover began, and nothing else is wrong with the input."""
        st = self.st
        if not (sig.reachable and not sig.silent and sig.rj_talking):
            return False
        if missing in ("unreachable", "silent"):
            return False
        return st.rj_seen_at is not None and (st.started_at is None or st.rj_seen_at >= st.started_at)

    def _start(self, reason: str, now: float, *, auto: bool, actor: str = "orchestrator") -> list[tuple[str, dict]]:
        st = self.st
        st.state, st.reason, st.since, st.started_at, st.auto = AI_TAKEOVER, reason, now, now, auto
        st.keep_ai, st.bridge_pending = False, True
        return [("takeover.start", self._details(by=actor if not auto else "orchestrator"))]

    def _handback(self, now: float, *, by: str) -> list[tuple[str, dict]]:
        st = self.st
        details = self._details(by=by, lasted_s=round(now - st.started_at) if st.started_at else None)
        st.state, st.since, st.keep_ai, st.bridge_pending = HUMAN_LIVE, now, False, False
        return [("takeover.handback", details)]

    def _details(self, **extra) -> dict:
        st = self.st
        return {"reason": st.reason, "reason_text": REASONS.get(st.reason or "", st.reason), "slot": st.slot,
                "program": st.program, "auto": st.auto, **extra}
