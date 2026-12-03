"""Music library scan, selection rules (the 'programmer'), and the schedule log."""
from __future__ import annotations

import difflib
import json
import logging
import random
import re
from collections import deque
from pathlib import Path

import rj_poc as rj
# The schedule log / state store lives in models/ (SQLAlchemy: SQLite by default, Postgres via
# DATABASE_URL). Re-exported here so existing imports keep working.
from models.store import Store  # noqa: F401

log = logging.getLogger("library")
AUDIO_EXT = {".wav", ".mp3", ".flac", ".ogg", ".m4a"}
MIN_INTRO_MS = 4000      # need at least this much instrumental intro to talk over


def scan_library(music_dir: Path) -> list[rj.Track]:
    tracks = []
    for p in sorted(Path(music_dir).rglob("*")):
        if p.suffix.lower() not in AUDIO_EXT:
            continue
        meta = p.with_suffix(".json")
        try:
            if meta.exists():
                tracks.append(rj.load_track(p, meta))
            else:
                log.warning("no sidecar json for %s -> plays without RJ talk-over", p.name)
                tracks.append(rj.Track(title=p.stem.replace("_", " ").title(), artist="Unknown", path=p, intro_ms=0))
        except Exception as e:  # bad json etc.
            log.warning("skipping %s: %s", p.name, e)
    return tracks


def scan_library_storage(storage=None, prefix: str = "music", music_dir: Path | None = None) -> list[rj.Track]:
    """Scan the library through media storage (ENG-098). Local backend: scans `music_dir` (or
    STORAGE_ROOT/<prefix>) in place. S3/MinIO: downloads audio + sidecars under `prefix` into the local
    cache (only what is missing) and scans the cache, so every Track.path is a local file playout can read."""
    if storage is None:
        from storage import get_storage
        storage = get_storage()
    if storage.name == "local":
        return scan_library(music_dir if music_dir is not None else storage.root / prefix)
    local = storage.fetch_prefix(prefix, AUDIO_EXT | {".json"})
    return scan_library(local)


class Selector:
    """Hard rules first (no repeats within song_gap, no same artist within artist_gap), then a
    weighted random pick that favours what has been off-air longest. Rules relax in steps rather
    than failing when the library is small."""

    def __init__(self, tracks, recent=None, song_gap: int = 3, artist_gap: int = 1, rng: random.Random | None = None):
        self.tracks = list(tracks)
        self.history: deque = deque(recent or [], maxlen=200)     # (path, artist), oldest -> newest
        self.song_gap, self.artist_gap = song_gap, artist_gap
        self.rng = rng or random.Random()

    def set_tracks(self, tracks):
        self.tracks = list(tracks)

    def record(self, track: rj.Track, air_at=None):
        self.history.append((str(track.path), track.artist))

    def _age(self, path: str) -> int:
        for i, (p, _) in enumerate(reversed(self.history), start=1):
            if p == path:
                return i
        return 10_000

    def pick(self, need_intro: bool = False, **_) -> rj.Track:
        if not self.tracks:
            raise LookupError("music library is empty")
        pool = [t for t in self.tracks if not need_intro or t.intro_ms >= MIN_INTRO_MS] or self.tracks
        hist = list(self.history)
        recent_paths = [p for p, _ in hist[-self.song_gap:]] if self.song_gap else []
        recent_artists = [a for _, a in hist[-self.artist_gap:]] if self.artist_gap else []
        eligible = []
        for rp, ra in ((recent_paths, recent_artists), (recent_paths[-1:], []), ([], [])):
            eligible = [t for t in pool if str(t.path) not in rp and t.artist not in ra]
            if eligible:
                break
        weights = [min(self._age(str(t.path)), 50) for t in eligible]
        return self.rng.choices(eligible, weights=weights)[0]


class Clock:
    """Cycles through a slot pattern, e.g. link,plain,break,plain,plain (a mini 'format clock')."""
    VALID = {"plain", "link", "break"}

    def __init__(self, pattern):
        self.pattern = [p.strip() for p in pattern if p.strip()]
        bad = set(self.pattern) - self.VALID
        if not self.pattern or bad:
            raise ValueError(f"bad clock pattern {pattern!r}; allowed: {sorted(self.VALID)}")
        self.i = 0

    def next(self) -> str:
        kind = self.pattern[self.i % len(self.pattern)]
        self.i += 1
        return kind


class RequestFile:
    """Listener dedications as JSON lines: {"name","message","status":"approved"}.
    Stand-in for the moderated requests table; a moderator (or a moderation job) sets
    status=approved. We still re-check the text against the banned list before airing."""

    def __init__(self, path: Path):
        self.path = Path(path)

    def next_approved(self):
        if not self.path.exists():
            return None
        rows = [json.loads(l) for l in self.path.read_text().splitlines() if l.strip()]
        chosen = None
        for r in rows:
            if r.get("status") == "approved":
                text = f"{r.get('name', '')} {r.get('message', '')}"
                if rj.BANNED.search(text):
                    r["status"] = "rejected"
                    continue
                r["status"] = "aired"
                chosen = (r.get("name", "a listener"), r.get("message", ""))
                break
        self.path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))
        return chosen


class StoreRequests:
    """Moderated listener requests from the database (API intake -> moderator approves). Same
    interface as RequestFile; `last` holds the full row of the request just taken (id, song_query)."""

    def __init__(self, store, escalator=None):
        self.store, self.escalator = store, escalator
        self.last: dict | None = None

    def _screen(self, r: dict):
        """Re-screen at air time (lists may have changed since approval). Returns (name, message) or None."""
        name, message = r.get("name") or "a listener", r.get("message") or ""
        try:
            from guardrails.checker import screen_listener_text
        except ImportError:
            return None if rj.BANNED.search(f"{name} {message}") else (name, message)
        res = screen_listener_text(name, message, escalator=self.escalator, source="request", ref_id=r["id"])
        return (res.name, res.message) if res.allowed else None

    def next_approved(self):
        self.last = None
        while True:
            r = self.store.next_approved_request()
            if r is None:
                return None
            got = self._screen(r)
            if got is None:
                self.store.set_request_status(r["id"], "rejected", note="failed screening at air time")
                continue
            self.last = r
            return got


class Requests:
    """First source with an approved request wins (database first, then the legacy requests.jsonl)."""

    def __init__(self, sources):
        self.sources = [s for s in sources if s is not None]
        self.last: dict | None = None

    def next_approved(self):
        for src in self.sources:
            got = src.next_approved()
            if got:
                self.last = getattr(src, "last", None)
                return got
        self.last = None
        return None


def match_track(query: str, tracks, cutoff: float = 0.6):
    """Best catalogue match for a listener's song request ("neon monsoon by sparrows")."""
    q = re.sub(r"\s+", " ", (query or "").lower()).strip()
    if not q or not tracks:
        return None
    best, best_score = None, 0.0
    for t in tracks:
        title = t.title.lower()
        full = f"{title} {t.artist.lower()}"
        score = max(difflib.SequenceMatcher(None, q, title).ratio(), difflib.SequenceMatcher(None, q, full).ratio(),
                    1.0 if title in q else 0.0)
        if score > best_score:
            best, best_score = t, score
    return best if best_score >= cutoff else None
