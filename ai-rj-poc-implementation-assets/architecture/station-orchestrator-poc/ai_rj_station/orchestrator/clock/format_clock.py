"""Format clock (ENG-022): the station hour as YAML config, not code.

A clock file lists slots in air order:

    id: default_hour
    slots:
      - {kind: station_id}
      - {kind: link, category: A}                       # RJ over the intro of an A-rotation song
      - {kind: plain, category: B}
      - {kind: news, when: {minute_between: [0, 10]}}   # only near the top of the hour
      - {kind: dedication, when: {has_dedication: true}}
      - {kind: promo, id: sponsor_x}
      - {kind: show, duration_s: 300, program: morning_magic}

Every key other than `kind`/`when` becomes `Slot.params`. The engineering-plan spelling
(`type: music, slot: A`, `type: rj_break, kind: weather_time`, `type: ad_or_promo`) is accepted too.
`schedule.yaml` maps weekday + HH:MM ranges to a clock id, with a `default`.

Hard-timed slots (`timed:` in schedule.yaml) are not part of any cycle: they air AT fixed minutes of
every hour, whichever clock is active, e.g. the news brief at :00 and :30 (ENG-056):

    timed:
      - {kind: news, at_minutes: [0, 30]}

The station asks `next_timed(t)` and fits the music before the boundary so the item starts on it.
A `news` slot inside a clock cycle is not aired (news only airs from a timed slot).

Conditions (`when:`) — a slot is skipped when any is false:
  weather_available / has_dedication: bool, compared with the `conditions` dict passed to next_slot
      (a missing key counts as False);
  minute_between: [a, b]  minute of the hour in [a, b] inclusive (wraps, e.g. [55, 5]);
  every_n_hours: N        hour % N == 0, and at most once in that hour;
  dayparts: [morning, ...] daypart of `now` (or conditions["daypart"]).
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta
from pathlib import Path

import yaml

log = logging.getLogger("clock")

SLOT_KINDS = {"plain", "link", "break", "weather_time", "back_announce", "news", "trivia", "dedication",
              "station_id", "jingle", "promo", "disclosure", "show"}
# Slots that are not followed by a song: short station audio and whole show blocks.
NON_TRACK_KINDS = {"station_id", "jingle", "promo", "show"}
WHEN_KEYS = {"weather_available", "has_dedication", "minute_between", "every_n_hours", "dayparts"}
DAYPARTS = ("morning", "afternoon", "evening", "night")
_TYPE_ALIASES = {"music": "plain", "song": "plain", "rj_link": "link", "ad_or_promo": "promo", "ad": "promo"}
_BREAK_ALIASES = {"news_brief": "news", "weather": "weather_time", "intro_next": "link"}
_DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


def daypart_of(now: datetime) -> str:
    """Same boundaries as rj_poc.daypart (kept local so this module stays dependency-free)."""
    h = now.hour
    return "morning" if 5 <= h < 11 else "afternoon" if 11 <= h < 16 else "evening" if 16 <= h < 21 else "night"


@dataclass
class Slot:
    kind: str
    params: dict = field(default_factory=dict)
    clock_id: str | None = None
    index: int | None = None          # position within the clock

    @property
    def needs_track(self) -> bool:
        """True when the slot is followed by (or talks over) a song; `track: false` overrides."""
        return bool(self.params.get("track", self.kind not in NON_TRACK_KINDS))

    @property
    def category(self) -> str | None:
        return self.params.get("category")


@dataclass
class SlotSpec:
    kind: str
    params: dict = field(default_factory=dict)
    when: dict = field(default_factory=dict)


def parse_slot(raw, where: str = "") -> SlotSpec:
    if isinstance(raw, str):
        raw = {"kind": raw}
    if not isinstance(raw, dict):
        raise ValueError(f"{where}: slot must be a mapping or a kind name, got {raw!r}")
    d = dict(raw)
    when = d.pop("when", None) or {}
    kind = d.pop("kind", None)
    typ = d.pop("type", None)
    if typ is not None:                       # engineering-plan spelling
        if typ == "rj_break":
            kind = _BREAK_ALIASES.get(kind, kind) or "break"
        elif typ == "rj_link":
            kind = "link"
        else:
            if kind is not None:
                d["subkind"] = kind
            kind = _TYPE_ALIASES.get(typ, typ)
    if "slot" in d and "category" not in d:
        d["category"] = d.pop("slot")
    if kind not in SLOT_KINDS:
        raise ValueError(f"{where}: unknown slot kind {kind!r}; allowed: {sorted(SLOT_KINDS)}")
    if not isinstance(when, dict) or set(when) - WHEN_KEYS:
        raise ValueError(f"{where}: bad `when` {when!r}; allowed keys: {sorted(WHEN_KEYS)}")
    mb = when.get("minute_between")
    if mb is not None and not (isinstance(mb, (list, tuple)) and len(mb) == 2
                               and all(isinstance(m, int) and 0 <= m <= 59 for m in mb)):
        raise ValueError(f"{where}: minute_between must be [a, b] with minutes 0..59")
    if "every_n_hours" in when and not (isinstance(when["every_n_hours"], int) and when["every_n_hours"] >= 1):
        raise ValueError(f"{where}: every_n_hours must be a positive integer")
    if "dayparts" in when and set(when["dayparts"]) - set(DAYPARTS):
        raise ValueError(f"{where}: dayparts must be among {DAYPARTS}")
    if kind == "show" and "duration_s" in d and float(d["duration_s"]) <= 0:
        raise ValueError(f"{where}: show duration_s must be > 0")
    return SlotSpec(kind, d, dict(when))


def load_clock_file(path: Path) -> tuple[str, list[SlotSpec]]:
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    if isinstance(data, list):
        data = {"slots": data}
    cid = str(data.get("id") or Path(path).stem)
    raw = data.get("slots", data.get("hour"))
    if not raw or not isinstance(raw, list):
        raise ValueError(f"{Path(path).name}: clock needs a non-empty `slots` list")
    specs = [parse_slot(s, f"{Path(path).name} slot {i}") for i, s in enumerate(raw)]
    if all(s.when for s in specs):
        raise ValueError(f"{Path(path).name}: at least one slot must be unconditional")
    return cid, specs


def load_clocks(directory) -> dict[str, list[SlotSpec]]:
    """Load every clock YAML in `directory` (schedule.yaml excluded). Raises ValueError on bad files."""
    clocks: dict[str, list[SlotSpec]] = {}
    for p in sorted(Path(directory).glob("*.y*ml")):
        if p.stem == "schedule":
            continue
        cid, specs = load_clock_file(p)
        if cid in clocks:
            raise ValueError(f"duplicate clock id {cid!r} ({p.name})")
        clocks[cid] = specs
    return clocks


def _hhmm(s) -> time:
    if isinstance(s, int):                    # YAML 1.1 reads 06:00 unquoted as sexagesimal minutes
        return time(s // 60 % 24, s % 60)
    h, m = str(s).split(":")
    return time(int(h) % 24, int(m))


def _days(spec) -> set[int]:
    if spec in (None, "all", "*"):
        return set(range(7))
    if spec == "weekdays":
        return set(range(5))
    if spec == "weekends":
        return {5, 6}
    items = spec if isinstance(spec, list) else [spec]
    out = set()
    for d in items:
        key = str(d).lower()[:3]
        if key not in _DAYS:
            raise ValueError(f"bad weekday {d!r}")
        out.add(_DAYS.index(key))
    return out


@dataclass
class DaypartRule:
    days: set
    start: time
    end: time
    clock: str
    name: str | None = None

    def matches(self, now: datetime) -> bool:
        t = now.time()
        if self.start <= self.end:
            return now.weekday() in self.days and self.start <= t < self.end
        # wraps midnight: the part after midnight belongs to the previous day's rule
        if t >= self.start:
            return now.weekday() in self.days
        return t < self.end and (now.weekday() - 1) % 7 in self.days


@dataclass
class TimedSlot:
    kind: str
    at_minutes: list[int]
    params: dict = field(default_factory=dict)


def parse_timed(raw, where: str = "") -> TimedSlot:
    if not isinstance(raw, dict):
        raise ValueError(f"{where}: timed slot must be a mapping, got {raw!r}")
    d = dict(raw)
    kind, minutes = d.pop("kind", None), d.pop("at_minutes", None)
    if kind not in SLOT_KINDS or kind in ("plain", "show"):
        raise ValueError(f"{where}: timed slot kind {kind!r} not allowed")
    if isinstance(minutes, int):
        minutes = [minutes]
    if not (isinstance(minutes, list) and minutes and all(isinstance(m, int) and 0 <= m <= 59 for m in minutes)):
        raise ValueError(f"{where}: at_minutes must be a list of minutes 0..59")
    return TimedSlot(kind, sorted(set(minutes)), d)


class DaypartMap:
    """weekday + HH:MM ranges -> clock id; first matching rule wins, else `default`."""

    def __init__(self, rules: list[DaypartRule], default: str, timed: list[TimedSlot] | None = None):
        self.rules, self.default = rules, default
        self.timed = list(timed or [])

    @classmethod
    def from_dict(cls, data: dict) -> "DaypartMap":
        rules = []
        for i, r in enumerate(data.get("dayparts", data.get("rules", [])) or []):
            try:
                rules.append(DaypartRule(_days(r.get("days")), _hhmm(r["start"]), _hhmm(r["end"]),
                                         str(r["clock"]), r.get("name")))
            except (KeyError, ValueError) as e:
                raise ValueError(f"schedule rule {i}: {e}") from e
        timed = [parse_timed(t, f"schedule timed slot {i}") for i, t in enumerate(data.get("timed") or [])]
        return cls(rules, str(data.get("default", "default_hour")), timed)

    @classmethod
    def load(cls, path) -> "DaypartMap":
        return cls.from_dict(yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {})

    def rule_for(self, now: datetime) -> DaypartRule | None:
        return next((r for r in self.rules if r.matches(now)), None)

    def clock_for(self, now: datetime) -> str:
        r = self.rule_for(now)
        return r.clock if r else self.default


class FormatClock:
    """Cycles through the active clock's slots; a clock change (daypart boundary) restarts the cycle."""

    def __init__(self, clocks: dict[str, list[SlotSpec]], schedule: DaypartMap | None = None,
                 default_id: str | None = None, *, default_conditions: dict | None = None, now_fn=datetime.now):
        if not clocks:
            raise ValueError("no clocks defined")
        self.clocks = clocks
        self.schedule = schedule
        self.default_id = default_id or (schedule.default if schedule else None) or next(iter(clocks))
        if self.default_id not in clocks:
            raise ValueError(f"default clock {self.default_id!r} not defined; have {sorted(clocks)}")
        if schedule:
            missing = {r.clock for r in schedule.rules} - set(clocks)
            if missing:
                raise ValueError(f"schedule references undefined clocks: {sorted(missing)}")
        self.default_conditions = dict(default_conditions or {})
        self.now_fn = now_fn
        self.current_id: str | None = None
        self.i = 0
        self._fired: dict = {}               # (clock, index) -> (date, hour) of last every_n_hours fire

    # ---- construction helpers ---------------------------------------------- #

    @classmethod
    def from_dir(cls, path=None, **kw) -> "FormatClock":
        if path is None:
            from paths import content_dir
            path = content_dir() / "clocks"
        path = Path(path)
        sched_file = next((p for p in (path / "schedule.yaml", path / "schedule.yml") if p.exists()), None)
        schedule = DaypartMap.load(sched_file) if sched_file else None
        return cls(load_clocks(path), schedule, **kw)

    @classmethod
    def from_pattern(cls, pattern, **kw) -> "FormatClock":
        """CLOCK_PATTERN compatibility: "link,plain,break" -> a single unconditional clock."""
        items = pattern.split(",") if isinstance(pattern, str) else list(pattern)
        kinds = [k.strip() for k in items if k.strip()]
        bad = set(kinds) - SLOT_KINDS
        if not kinds or bad:
            raise ValueError(f"bad clock pattern {pattern!r}; allowed: {sorted(SLOT_KINDS)}")
        return cls({"pattern": [SlotSpec(k) for k in kinds]}, None, "pattern", **kw)

    # ---- state ------------------------------------------------------------- #

    def active_clock(self, now: datetime) -> str:
        cid = self.schedule.clock_for(now) if self.schedule else self.default_id
        return cid if cid in self.clocks else self.default_id

    def snapshot(self):
        return (self.current_id, self.i, dict(self._fired))

    def restore(self, state) -> None:
        self.current_id, self.i, fired = state
        self._fired = dict(fired)

    def _ok(self, spec: SlotSpec, idx: int, cid: str, now: datetime, cond: dict) -> bool:
        w = spec.when
        for key in ("weather_available", "has_dedication"):
            if key in w and bool(cond.get(key, False)) != bool(w[key]):
                return False
        if "minute_between" in w:
            a, b = w["minute_between"]
            m = now.minute
            if not (a <= m <= b if a <= b else (m >= a or m <= b)):
                return False
        if "dayparts" in w and (cond.get("daypart") or daypart_of(now)) not in w["dayparts"]:
            return False
        if "every_n_hours" in w:
            if now.hour % int(w["every_n_hours"]) != 0:
                return False
            if self._fired.get((cid, idx)) == (now.date(), now.hour):
                return False
        return True

    def next_slot(self, now: datetime | None = None, conditions: dict | None = None) -> Slot:
        """Next slot to air at `now` (pass the item's air time). Conditional slots that are false are
        skipped; if a whole cycle is skipped, returns a plain song slot."""
        now = now or self.now_fn()
        cond = {**self.default_conditions, **(conditions or {})}
        cid = self.active_clock(now)
        if cid != self.current_id:
            if self.current_id is not None:
                log.info("clock switch %s -> %s at %s", self.current_id, cid, now.strftime("%a %H:%M"))
            self.current_id, self.i = cid, 0
        specs = self.clocks[cid]
        for _ in range(len(specs)):
            idx = self.i % len(specs)
            self.i += 1
            spec = specs[idx]
            if self._ok(spec, idx, cid, now, cond):
                if "every_n_hours" in spec.when:
                    self._fired[(cid, idx)] = (now.date(), now.hour)
                return Slot(spec.kind, dict(spec.params), cid, idx)
        return Slot("plain", {}, cid, None)

    @property
    def timed(self) -> list[TimedSlot]:
        return self.schedule.timed if self.schedule else []

    def next_timed(self, after: datetime, kinds=None) -> tuple[Slot, datetime] | None:
        """Earliest hard-timed slot starting at or after `after` (within the next 2 hours)."""
        best = None
        base = after.replace(minute=0, second=0, microsecond=0)
        for spec in self.timed:
            if kinds is not None and spec.kind not in kinds:
                continue
            for h in (0, 1, 2):
                for m in spec.at_minutes:
                    at = base + timedelta(hours=h, minutes=m)
                    if at >= after and (best is None or at < best[1]):
                        best = (Slot(spec.kind, {**spec.params, "timed": True, "at": at.isoformat(timespec="minutes")},
                                     "timed", None), at)
        return best

    def next(self) -> str:
        """Legacy library.Clock API: just the slot kind."""
        return self.next_slot(self.now_fn()).kind
