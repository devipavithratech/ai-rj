"""Rule-based music selector (ENG-023 hard constraints, ENG-024 soft scoring).

Drop-in for library.Selector (`pick(need_intro=...)`, `record(track)`, `set_tracks(tracks)`) with
extra keyword arguments. Pipeline per pick:

  1. Protected rules: track active, licence not expired (and present when `require_licence`),
     explicit tracks only in `explicit_dayparts`. Only ignored if they would exclude the whole
     library (logged as a warning).
  2. Relaxable rules, loosened in this order until something is eligible (RELAX_LADDER): rotation
     category, instrumental intro, language quota, artist time gap (halved, quartered, dropped), song
     time gap (same), then the item-count minimums. Gaps are measured from the air time (`air_at`);
     the item-count gaps also cover history without timestamps.
  3. Soft score = weighted freshness, energy-curve fit, BPM flow (jumps > bpm_jump penalised),
     popularity, mood, duration fit, optional similarity + a random term; weighted-random among
     the top-K.
"""
from __future__ import annotations

import logging
import random
from collections import Counter, deque
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

log = logging.getLogger("selector")

MIN_INTRO_MS = 4000          # same as library.MIN_INTRO_MS
DAYPART_BOUNDS = {"morning": (5, 11), "afternoon": (11, 16), "evening": (16, 21), "night": (21, 29)}
DEFAULT_ENERGY_CURVE = {     # daypart -> target energy, or [start, end] ramp across the daypart
    "morning": [0.55, 0.8],
    "afternoon": 0.7,
    "evening": [0.75, 0.6],
    "night": [0.5, 0.3],
}
DEFAULT_WEIGHTS = {"freshness": 0.30, "energy": 0.20, "tempo": 0.20, "popularity": 0.10,
                   "mood": 0.10, "duration": 0.10, "similarity": 0.15, "random": 0.10}
# Relaxation ladder: (label, change). Time gaps shrink by halves before they go; the item-count
# minimums (never the same song within song_gap_items items) are the very last thing dropped.
RELAX_LADDER = [
    ("category", {"category": False}), ("intro", {"intro": False}), ("quota", {"quota": False}),
    ("artist_gap/2", {"artist": 0.5}), ("artist_gap/4", {"artist": 0.25}), ("artist_gap_time", {"artist": 0.0}),
    ("song_gap/2", {"song": 0.5}), ("song_gap/4", {"song": 0.25}), ("song_gap_time", {"song": 0.0}),
    ("artist_gap_items", {"artist_items": False}), ("song_gap_items", {"song_items": False}),
]


def daypart_of(now: datetime) -> str:
    h = now.hour
    return "morning" if 5 <= h < 11 else "afternoon" if 11 <= h < 16 else "evening" if 16 <= h < 21 else "night"


@dataclass
class SelectorConfig:
    song_gap_min: float = 60
    artist_gap_min: float = 240
    song_gap_items: int = 3
    artist_gap_items: int = 1
    language_quota: dict | None = None        # language -> max share of songs in any quota window
    quota_window_min: float = 60
    quota_min_plays: int = 3                  # don't enforce the quota on fewer plays than this
    explicit_dayparts: set = field(default_factory=lambda: {"night"})
    require_licence: bool = False
    energy_curve: dict = field(default_factory=lambda: dict(DEFAULT_ENERGY_CURVE))
    bpm_jump: float = 25
    weights: dict = field(default_factory=lambda: dict(DEFAULT_WEIGHTS))
    top_k: int = 5
    min_intro_ms: int = MIN_INTRO_MS

    @classmethod
    def from_dict(cls, d: dict | None) -> "SelectorConfig":
        d = dict(d or {})
        if "explicit_dayparts" in d:
            d["explicit_dayparts"] = set(d["explicit_dayparts"])
        if "weights" in d:
            d["weights"] = {**DEFAULT_WEIGHTS, **d["weights"]}
        known = set(cls.__dataclass_fields__)
        unknown = set(d) - known
        if unknown:
            raise ValueError(f"unknown selector config keys: {sorted(unknown)}")
        return cls(**d)


@dataclass
class HistItem:
    path: str
    artist: str
    played_at: datetime | None = None
    language: str | None = None
    bpm: float | None = None


def _norm_path(p) -> str:
    return str(Path(p)) if p else ""


def _hist(item) -> HistItem:
    """Accepts HistItem, dict, Track, or a (path, artist[, played_at, language, bpm]) tuple."""
    if isinstance(item, HistItem):
        return item
    if isinstance(item, dict):
        return HistItem(_norm_path(item.get("path") or item.get("track_path")), item.get("artist") or "",
                        item.get("played_at") or item.get("air_at"), item.get("language"), item.get("bpm"))
    if hasattr(item, "path"):                 # a Track
        return HistItem(str(item.path), item.artist, None, getattr(item, "language", None),
                        getattr(item, "bpm", None))
    vals = list(item) + [None] * 5
    played = vals[2]
    if isinstance(played, str):
        try:
            played = datetime.fromisoformat(played)
        except ValueError:
            played = None
    return HistItem(_norm_path(vals[0]), vals[1] or "", played, vals[3], vals[4])


def _minutes_between(a: datetime, b: datetime) -> float:
    if (a.tzinfo is None) != (b.tzinfo is None):
        a, b = a.replace(tzinfo=None), b.replace(tzinfo=None)
    return abs((a - b).total_seconds()) / 60


def _artist_key(artist: str) -> str | None:
    a = (artist or "").strip().lower()
    return None if a in ("", "unknown", "various artists") else a


def _expired(track, today: date) -> bool:
    exp = getattr(track, "licence_expires", None)
    if not exp:
        return False
    try:
        return date.fromisoformat(str(exp)[:10]) < today
    except ValueError:
        log.warning("bad licence_expires %r on %s -> treating as expired", exp, getattr(track, "title", "?"))
        return True


def tempo_flow(prev_bpm: float | None, bpm: float | None, jump: float = 25) -> float:
    """1.0 for a smooth tempo change, falling to 0 as the jump grows past `jump` BPM; 0.75 if unknown."""
    if not prev_bpm or not bpm:
        return 0.75
    d = abs(float(bpm) - float(prev_bpm))
    return 1.0 if d <= jump else max(0.0, 1.0 - (d - jump) / jump)


def target_energy(curve: dict, now: datetime, daypart: str | None = None) -> float:
    dp = daypart or daypart_of(now)
    v = curve.get(dp, 0.6)
    if not isinstance(v, (list, tuple)):
        return float(v)
    start, end = DAYPART_BOUNDS.get(dp, (0, 24))
    hour = now.hour + now.minute / 60
    if hour < start:
        hour += 24
    pos = min(1.0, max(0.0, (hour - start) / (end - start)))
    return float(v[0] + (v[1] - v[0]) * pos)


curve_energy = target_energy      # alias: pick() has a `target_energy` keyword


class RuleSelector:
    def __init__(self, tracks, history=None, config: SelectorConfig | None = None,
                 rng: random.Random | None = None, now_fn=datetime.now, similarity_fn=None):
        self.config = config or SelectorConfig()
        # (a, b) -> 0..1 for pick(like=...). None = metadata cosine (selector.similarity.similarity);
        # selector.similarity.StoreSimilarity(store) uses stored embeddings / pgvector (ENG-103).
        self.similarity_fn = similarity_fn
        self.rng = rng or random.Random()
        self.now_fn = now_fn
        self.history: deque = deque((_hist(h) for h in (history or [])), maxlen=500)
        self.last_pick: dict = {}
        self.set_tracks(tracks)

    # ---- library.Selector-compatible API ----------------------------------- #

    def set_tracks(self, tracks) -> None:
        self.tracks = list(tracks)
        self._by_path = {str(t.path): t for t in self.tracks}

    def record(self, track, air_at: datetime | None = None) -> None:
        self.history.append(HistItem(str(track.path), track.artist, air_at or self.now_fn(),
                                     getattr(track, "language", None), getattr(track, "bpm", None)))

    def snapshot(self):
        return list(self.history), self.rng.getstate()

    def restore(self, state) -> None:
        hist, rng_state = state
        self.history = deque(hist, maxlen=self.history.maxlen)
        self.rng.setstate(rng_state)

    def peek(self, need_intro: bool = False, **kw):
        """What pick() would return, without consuming randomness (for link segments that need
        to know the next song ahead of time)."""
        state = self.snapshot()
        try:
            return self.pick(need_intro, **kw)
        finally:
            self.restore(state)

    # ---- rules ------------------------------------------------------------- #

    def _protected_ok(self, t, today: date, dp: str) -> bool:
        if not getattr(t, "active", True) or _expired(t, today):
            return False
        if self.config.require_licence and not getattr(t, "licence", None):
            return False
        if getattr(t, "explicit", False) and dp not in self.config.explicit_dayparts:
            return False
        return True

    def _rule_factory(self, now: datetime, need_intro: bool, category: str | None):
        """Returns make(step) -> predicate for one rung of the relaxation ladder."""
        cfg, hist = self.config, list(self.history)
        timed = [(h, _minutes_between(now, h.played_at)) for h in hist if h.played_at is not None]

        lang_counts: Counter = Counter()
        if cfg.language_quota:
            window = [h for h, gap in timed if gap <= cfg.quota_window_min] if timed else hist[-15:]
            lang_counts.update(h.language for h in window if h.language)
        total = sum(lang_counts.values())

        def quota_ok(t) -> bool:
            q = (cfg.language_quota or {}).get(getattr(t, "language", None))
            if q is None or total < cfg.quota_min_plays:
                return True
            return (lang_counts[t.language] + 1) / (total + 1) <= q + 1e-9

        def category_ok(t) -> bool:
            if not category:
                return True
            cat = str(category).lower()
            tags = {str(x).lower() for x in (getattr(t, "tags", None) or [])}
            return cat in tags or str(getattr(t, "category", "") or "").lower() == cat

        def make(step: dict):
            songs, artists = set(), set()
            if step["song_items"] and cfg.song_gap_items:
                songs |= {h.path for h in hist[-cfg.song_gap_items:]}
            if step["artist_items"] and cfg.artist_gap_items:
                artists |= {_artist_key(h.artist) for h in hist[-cfg.artist_gap_items:]}
            for h, gap in timed:
                if gap < cfg.song_gap_min * step["song"]:
                    songs.add(h.path)
                if gap < cfg.artist_gap_min * step["artist"]:
                    artists.add(_artist_key(h.artist))
            artists.discard(None)

            def ok(t) -> bool:
                return ((not step["category"] or category_ok(t))
                        and (not step["intro"] or not need_intro or (t.intro_ms or 0) >= cfg.min_intro_ms)
                        and (not step["quota"] or quota_ok(t))
                        and _artist_key(t.artist) not in artists
                        and str(t.path) not in songs)
            return ok
        return make

    # ---- scoring ----------------------------------------------------------- #

    def _freshness(self, t, now: datetime) -> float:
        path = str(t.path)
        for age, h in enumerate(reversed(self.history), start=1):
            if h.path == path:
                by_items = min(age, 20) / 20
                by_time = min(_minutes_between(now, h.played_at) / 720, 1.0) if h.played_at else 0.0
                return max(by_items, by_time)
        return 1.0

    def _prev_bpm(self) -> float | None:
        if not self.history:
            return None
        h = self.history[-1]
        if h.bpm:
            return h.bpm
        t = self._by_path.get(h.path)
        return getattr(t, "bpm", None) if t else None

    def score(self, t, now: datetime, *, target_e: float, prev_bpm, mood=None, target_duration_s=None,
              like=None) -> tuple[float, dict]:
        cfg = self.config
        parts = {
            "freshness": self._freshness(t, now),
            "energy": 1 - abs(t.energy - target_e) if getattr(t, "energy", None) is not None else 0.5,
            "tempo": tempo_flow(prev_bpm, getattr(t, "bpm", None), cfg.bpm_jump),
            "popularity": min(1.0, max(0.0, float(getattr(t, "popularity", 0.5) or 0.0))),
            "mood": (1.0 if getattr(t, "mood", None) == mood else 0.0) if mood else 0.5,
            "duration": 0.5,
            "similarity": 0.5,
        }
        dur = getattr(t, "duration_s", 0.0) or 0.0
        if target_duration_s and dur > 0:
            parts["duration"] = max(0.0, 1 - abs(dur - target_duration_s) / target_duration_s)
        if like is not None:
            fn = self.similarity_fn
            if fn is None:
                from selector.similarity import similarity as fn
            parts["similarity"] = fn(like, t)
        w = cfg.weights
        total = sum(w.get(k, 0.0) * v for k, v in parts.items())
        return total, parts

    # ---- pick -------------------------------------------------------------- #

    def pick(self, need_intro: bool = False, *, air_at: datetime | None = None, daypart: str | None = None,
             target_duration_s: float | None = None, exclude=(), category: str | None = None,
             mood: str | None = None, target_energy: float | None = None, like=None):
        if not self.tracks:
            raise LookupError("music library is empty")
        now = air_at or self.now_fn()
        dp = daypart or daypart_of(now)
        excl = {str(getattr(e, "path", e)) for e in exclude}
        base = [t for t in self.tracks if str(t.path) not in excl] or list(self.tracks)
        relaxed: list[str] = []
        pool = [t for t in base if self._protected_ok(t, now.date(), dp)]
        if not pool:
            log.warning("all %d tracks blocked by licence/explicit/active rules at %s (%s) -> ignoring them",
                        len(base), now.strftime("%H:%M"), dp)
            pool, relaxed = base, ["protected"]
        make = self._rule_factory(now, need_intro, category)
        step = {"category": True, "intro": True, "quota": True, "artist": 1.0, "song": 1.0,
                "artist_items": True, "song_items": True}
        eligible = []
        for label, change in [("", {})] + RELAX_LADDER:
            step.update(change)
            if label:
                relaxed.append(label)
            ok = make(step)
            eligible = [t for t in pool if ok(t)]
            if eligible:
                break
        eligible = eligible or pool
        if relaxed and relaxed != ["category"]:
            log.debug("selector relaxed %s (%d eligible of %d)", ",".join(relaxed), len(eligible), len(self.tracks))

        tgt = target_energy if target_energy is not None else curve_energy(self.config.energy_curve, now, dp)
        prev_bpm = self._prev_bpm()
        scored = []
        for t in eligible:
            s, parts = self.score(t, now, target_e=tgt, prev_bpm=prev_bpm, mood=mood,
                                  target_duration_s=target_duration_s, like=like)
            s += self.config.weights.get("random", 0.0) * self.rng.random()
            scored.append((s, t, parts))
        scored.sort(key=lambda x: -x[0])
        top = scored[:max(1, self.config.top_k)]
        choice = self.rng.choices(top, weights=[max(s, 1e-3) for s, _, _ in top])[0]
        self.last_pick = {"track": choice[1].title, "score": round(choice[0], 3), "parts": choice[2],
                          "relaxed": relaxed, "daypart": dp, "target_energy": round(tgt, 3),
                          "top": [(t.title, round(s, 3)) for s, t, _ in top]}
        return choice[1]
