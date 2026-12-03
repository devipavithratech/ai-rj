"""Trivia and "on this day" facts (ENG-057) from the content registry's trivia corpus plus track facts."""
from __future__ import annotations

import datetime as dt
import random
from collections import deque


class Trivia:
    def __init__(self, corpus: dict, rng: random.Random | None = None, cooldown: int = 20):
        self.corpus = corpus or {}
        self.rng = rng or random.Random()
        self.recent: deque[str] = deque(maxlen=cooldown)

    def on_this_day(self, day: dt.date) -> list[str]:
        return list((self.corpus.get("on_this_day") or {}).get(day.strftime("%m-%d"), []))

    def pick(self, day: dt.date, track=None, n: int = 1) -> list[str]:
        """Prefer today's facts, then facts about the next song, then the general pool; avoid repeats."""
        pools = [self.on_this_day(day), list(getattr(track, "facts", []) or []), list(self.corpus.get("general") or [])]
        out: list[str] = []
        for pool in pools:
            fresh = [f for f in pool if f not in self.recent and f not in out]
            self.rng.shuffle(fresh)
            out += fresh[: n - len(out)]
            if len(out) >= n:
                break
        for f in out:
            self.recent.append(f)
        return out
