"""External music feed (MUSIC_SOURCE=feed): the songs come from a live Shoutcast/Icecast stream that
Liquidsoap relays (CLIENT_FEED_URL), and the orchestrator only adds RJ breaks between them.

FeedWatcher reads the stream's in-band ICY metadata (StreamTitle) so the orchestrator knows which
song is on and when it changes: breaks are queued right at a song change, and the RJ can name the
song that just ended. Works with any Shoutcast v1/v2 or Icecast server that sends `icy-metaint`.
"""
from __future__ import annotations

import logging
import re
import time
import urllib.request
from pathlib import Path

import rj_poc as rj

log = logging.getLogger("feed")

# Site tags that download portals stamp into titles ("Kodi Aruvi-Masstamilan.In"): a word with a
# dot and a short TLD, optionally glued to the title with a dash / brackets.
_SITE = re.compile(r"\s*[-|:(\[]?\s*\b(?:www\.)?\w+\.(?:in|com|net|org|fm|co|info|me|io|cc|to|mobi|xyz|dev|one|app|site)\b[)\]]?",
                   re.IGNORECASE)
_STREAM_TITLE = re.compile(rb"StreamTitle='(.*?)';", re.DOTALL)


def read_icy_title(url: str, timeout: float = 8.0, max_bytes: int = 256 * 1024) -> str | None:
    """Current StreamTitle of a Shoutcast/Icecast stream, or None (no metadata / unreachable).
    Reads at most one metadata interval of audio (8-16 KB on most servers), then disconnects."""
    req = urllib.request.Request(url, headers={"Icy-MetaData": "1", "User-Agent": "ai-rj-orchestrator/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        metaint = int(resp.headers.get("icy-metaint") or 0)
        if metaint <= 0 or metaint > max_bytes:
            return None
        resp.read(metaint)
        size = resp.read(1)
        if not size:
            return None
        block = resp.read(size[0] * 16)
    m = _STREAM_TITLE.search(block)
    return m.group(1).decode("utf-8", "replace").strip() if m else None


def clean_title(raw: str) -> tuple[str, str]:
    """(title, artist) from an ICY StreamTitle, conventionally "Artist - Title"."""
    text = _SITE.sub("", raw or "")
    parts = [p.strip(" -_|:") for p in re.split(r"\s+-\s+|\s*-\s*$", text) if p.strip(" -_|:")]
    if len(parts) >= 2:
        return " - ".join(parts[1:]), parts[0]
    return (parts[0] if parts else (raw or "").strip()), ""


class FeedWatcher:
    """Polls the feed's StreamTitle at most every `every_s` seconds. Never raises."""

    def __init__(self, url: str, every_s: float = 5.0, reader=read_icy_title, clock=time.time):
        self.url, self.every_s, self.reader, self.clock = url, every_s, reader, clock
        self.raw: str | None = None          # current StreamTitle
        self.previous: str | None = None     # the one before it (the song that just ended)
        self.changed_at: float | None = None
        self.has_titles = False              # the feed has sent at least one title
        self.errors = 0
        self._last_poll = 0.0
        self.last_ok: float | None = None    # last successful read (mirror mode: is the stream reachable?)
        self.current: str = ""               # what the stream says now, "" while its title is empty

    def poll(self) -> bool:
        """True when the title changed since the last poll."""
        now = self.clock()
        if now - self._last_poll < self.every_s:
            return False
        self._last_poll = now
        try:
            raw = self.reader(self.url)
        except Exception as e:
            self.errors += 1
            log.debug("feed title unavailable (%s: %s)", type(e).__name__, e)
            return False
        self.last_ok = now
        self.current = (raw or "").strip()
        if not raw:
            return False
        self.has_titles = True
        if raw == self.raw:
            return False
        first = self.raw is None
        self.previous, self.raw, self.changed_at = self.raw, raw, now
        if not first:
            log.info("feed: now playing %r", raw)
        return not first

    def changed_since(self, t: float) -> bool:
        return self.changed_at is not None and self.changed_at >= t and self.previous is not None

    @staticmethod
    def track(raw: str | None) -> rj.Track | None:
        """A catalogue-less Track for the context builder ("That was <title> by <artist>")."""
        if not raw:
            return None
        title, artist = clean_title(raw)
        return rj.Track(title=title, artist=artist, path=Path("feed"), intro_ms=0)

    def status(self) -> dict:
        return {"url": self.url, "title": self.raw, "previous": self.previous, "has_titles": self.has_titles,
                "errors": self.errors}


RJ_TITLE = re.compile(r"^\s*RJ\b", re.IGNORECASE)


def is_rj_title(raw: str | None) -> bool:
    """The live stream names its RJ instead of a song ("RJ JanaaniShree", no artist) while the RJ talks."""
    title, artist = clean_title(raw or "")
    return bool(RJ_TITLE.match(title or "")) and not artist


class LiveSignal:
    """Mirror mode: the live stream's state as a signal - is its RJ talking, or is a song playing?
    Only metadata is read here (FeedWatcher); Liquidsoap relays the audio separately (Live stream switch).

    - "rj":   the title is an RJ name with no artist, or the title has been empty for > rj_min_s
    - "song": a song title ("Artist - Title")
    A new state must hold for debounce_s before it counts (the stream re-sends titles). The signal is
    unusable when the stream is unreachable (no good read for unreachable_s), has never sent a title, or has
    shown only songs for longer than songs_only_max_s (no RJ breaks to follow)."""

    def __init__(self, watcher: FeedWatcher, *, debounce_s: float = 5.0, rj_min_s: float = 20.0,
                 songs_only_max_s: float = 1800.0, unreachable_s: float = 60.0, clock=None):
        self.watcher = watcher
        self.debounce_s, self.rj_min_s = debounce_s, rj_min_s
        self.songs_only_max_s, self.unreachable_s = songs_only_max_s, unreachable_s
        self.clock = clock or watcher.clock
        self.state: str | None = None            # "rj" | "song" (debounced)
        self.since: float | None = None          # when `state` started
        self.title: str = ""                     # the live title behind the state
        self._cand: str | None = None
        self._cand_since: float | None = None
        self._cand_title = ""
        self._blank_since: float | None = None
        self._last_rj: float | None = None
        self.changes = 0

    def _candidate(self, raw: str, now: float) -> str | None:
        if not raw:
            if self._blank_since is None:
                self._blank_since = now
            return "rj" if now - self._blank_since >= self.rj_min_s else None
        self._blank_since = None
        return "rj" if is_rj_title(raw) else "song"

    def poll(self) -> bool:
        """Read the stream (rate-limited by the watcher); True when the debounced state changed."""
        self.watcher.poll()
        now = self.clock()
        raw = self.watcher.current
        cand = self._candidate(raw, now)
        if cand is None:
            return False
        if cand != self._cand or (cand == "song" and raw != self._cand_title):
            self._cand, self._cand_since, self._cand_title = cand, now, raw
        if cand == "rj":
            self._last_rj = now
        if cand != self.state and now - (self._cand_since or now) >= self.debounce_s:
            self.state, self.since, self.title = cand, self._cand_since, raw
            self.changes += 1
            log.info("live signal: %s (%r)", "RJ talking" if cand == "rj" else "song", raw)
            return True
        if cand == self.state == "song" and raw and raw != self.title and now - self._cand_since >= self.debounce_s:
            self.title = raw                     # next song on the live stream (state unchanged)
        return False

    @property
    def rj_talking(self) -> bool:
        return self.state == "rj"

    def usable(self) -> bool:
        now = self.clock()
        w = self.watcher
        if w.last_ok is None or now - w.last_ok > self.unreachable_s or not (w.has_titles or self.state):
            return False
        if self.state is None:
            return False
        if self.state == "song":
            ref = self._last_rj if self._last_rj is not None else self.since
            if ref is not None and now - ref > self.songs_only_max_s:
                return False
        return True

    def song(self) -> tuple[str, str]:
        """(title, artist) of the live song, or ("", "")."""
        if self.state != "song":
            return "", ""
        return clean_title(self.title)

    def snapshot(self) -> dict:
        now = self.clock()
        title, artist = clean_title(self.title) if self.title else ("", "")
        return {"source": "live", "usable": self.usable(), "rj_talking": self.rj_talking, "state": self.state,
                "title": title, "artist": artist, "raw": self.title,
                "since_s": round(now - self.since) if self.since else None, "url": self.watcher.url}
