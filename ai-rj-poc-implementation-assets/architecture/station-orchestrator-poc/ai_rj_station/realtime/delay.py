"""Broadcast delay line + dump button (ENG-085).

Live audio is written in (`write`) and the on-air feed pulls it out (`read`) at real-time rate.
Every byte airs at least `delay_s` after it was written, so a moderator who hears something bad
on the (undelayed) monitor has `delay_s` to press DUMP.

`dump()` throws away everything buffered - that audio never airs - and plays a short bleep, then
the filler (e.g. a station jingle, default silence) while the delay rebuilds from new input.
This is the standard "dump and rebuild" behaviour; time-stretch rebuilding is out of PoC scope.

Bytes are s16 PCM in `fmt`. In production the reader is the Liquidsoap harbor input feeder
(ENG-084) pulling one 20 ms frame per tick; the writer is the call session's air sink.
"""
from __future__ import annotations

import logging
import threading
import time
from collections import deque
from dataclasses import dataclass

from .audio import TTS_FORMAT, AudioFormat, tone

log = logging.getLogger("realtime.delay")


class DelayLine:
    """Every written byte is stamped `release_at = now + delay_s` and can only be read after that,
    so the delay holds even when the live source is bursty (TTS renders faster than real time) or
    goes quiet. Reads with nothing releasable return the bleep (after a dump) or the filler."""

    def __init__(self, delay_s: float = 7.0, fmt: AudioFormat = TTS_FORMAT, *, filler: bytes | None = None,
                 bleep: bytes | None = None, max_s: float = 120.0, clock=time.monotonic):
        self.fmt, self.clock = fmt, clock
        self._lock = threading.Lock()
        self._segs: deque[list] = deque()              # [release_at, bytearray]
        self._nbytes = 0
        self.set_delay(delay_s)
        self.max_bytes = fmt.frame_bytes(max_s * 1000)
        self.filler = filler or b""                    # looped while nothing is releasable; empty -> silence
        self.bleep = tone(1000, 0.4, fmt, amp=0.25) if bleep is None else bleep
        self._pending_bleep = b""
        self._filler_pos = 0
        self.dumped_bytes = self.overflow_bytes = self.written_bytes = self.aired_bytes = 0

    def set_delay(self, delay_s: float) -> None:
        """Applies to audio written from now on (already-stamped audio keeps its release time)."""
        if not 0 <= delay_s <= 30:
            raise ValueError("delay must be between 0 and 30 seconds")
        self.delay_s = delay_s

    @property
    def buffered_s(self) -> float:
        return self.fmt.seconds(self._nbytes)

    @property
    def building(self) -> bool:
        """True while nothing is old enough to air (start-up or right after a dump)."""
        with self._lock:
            return not self._segs or self._segs[0][0] > self.clock()

    def write(self, pcm: bytes) -> None:
        if not pcm:
            return
        with self._lock:
            release = self.clock() + self.delay_s
            if self._segs and abs(self._segs[-1][0] - release) < 0.02:
                self._segs[-1][1] += pcm                # same instant: extend the tail segment
            else:
                self._segs.append([release, bytearray(pcm)])
            self._nbytes += len(pcm)
            self.written_bytes += len(pcm)
            while self._nbytes > self.max_bytes and self._segs:   # writer far ahead: drop oldest
                old = self._segs.popleft()
                self._nbytes -= len(old[1])
                self.overflow_bytes += len(old[1])
                log.warning("delay line overflow: dropped %.2fs", self.fmt.seconds(len(old[1])))

    def _fill(self, n: int) -> bytes:
        out = bytearray()
        if self._pending_bleep:
            take = self._pending_bleep[:n]
            self._pending_bleep = self._pending_bleep[len(take):]
            out += take
        if len(out) < n and self.filler:
            while len(out) < n:
                piece = self.filler[self._filler_pos:self._filler_pos + n - len(out)]
                out += piece
                self._filler_pos = (self._filler_pos + len(piece)) % len(self.filler)
        out += bytes(n - len(out))
        return bytes(out)

    def read(self, nbytes: int) -> bytes:
        """Next `nbytes` for air: released live audio first, then bleep/filler for the remainder.
        A pending bleep (after a dump) always plays out before any new live audio."""
        nbytes -= nbytes % self.fmt.block_align
        with self._lock:
            if self._pending_bleep:
                return self._fill(nbytes)
            now, out = self.clock(), bytearray()
            while len(out) < nbytes and self._segs and self._segs[0][0] <= now:
                seg = self._segs[0][1]
                take = seg[:nbytes - len(out)]
                out += take
                del seg[:len(take)]
                if not seg:
                    self._segs.popleft()
            self._nbytes -= len(out)
            self.aired_bytes += len(out)
            if len(out) < nbytes:
                out += self._fill(nbytes - len(out))
            return bytes(out)

    def dump(self) -> float:
        """Drop all buffered audio (it never airs) and queue the bleep. Returns seconds dumped."""
        with self._lock:
            n = self._nbytes
            self._segs.clear()
            self._nbytes = 0
            self.dumped_bytes += n
            self._pending_bleep = self.bleep
            self._filler_pos = 0
        log.warning("DUMP: %.2fs of delayed audio discarded", self.fmt.seconds(n))
        return self.fmt.seconds(n)

    def flush(self) -> None:
        """Barge-in support when the delay line is used as a sink: discard without a bleep."""
        with self._lock:
            self._segs.clear()
            self._nbytes = 0


@dataclass
class DumpEvent:
    at: float
    actor: str
    seconds: float
    reason: str | None


class DelayControl:
    """Moderator-facing control API (ENG-085 + ENG-059): dump, change delay, status.
    Plain class so the API layer (Agent E) or a CLI can call it; audit goes to a duck-typed store."""

    def __init__(self, line: DelayLine, store=None, clock=time.time):
        self.line, self.store, self.clock = line, store, clock
        self.events: list[DumpEvent] = []

    def dump(self, actor: str, reason: str | None = None) -> DumpEvent:
        ev = DumpEvent(self.clock(), actor, self.line.dump(), reason)
        self.events.append(ev)
        self._audit("delay.dump", {"seconds": round(ev.seconds, 2), "reason": reason}, actor)
        return ev

    def set_delay(self, seconds: float, actor: str) -> None:
        self.line.set_delay(seconds)
        self._audit("delay.set", {"seconds": seconds}, actor)

    def status(self) -> dict:
        ln = self.line
        return {"delay_s": ln.delay_s, "buffered_s": round(ln.buffered_s, 2), "building": ln.building,
                "dumps": len(self.events), "dumped_s": round(ln.fmt.seconds(ln.dumped_bytes), 2),
                "aired_s": round(ln.fmt.seconds(ln.aired_bytes), 2),
                "overflow_s": round(ln.fmt.seconds(ln.overflow_bytes), 2)}

    def _audit(self, action: str, details: dict, actor: str) -> None:
        if self.store is not None and hasattr(self.store, "audit"):
            try:
                self.store.audit(actor, action, details)
            except Exception as e:
                log.warning("audit failed: %s", e)
