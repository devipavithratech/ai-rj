"""Anti-repetition (ENG-030): word n-gram similarity against a rolling window of aired RJ lines
(regenerate when > 0.6) and a catchphrase cooldown table (default: once per 2 hours / 8 items)."""
from __future__ import annotations

import re
import threading
import time
from collections import deque
from pathlib import Path

import yaml

from guardrails.normalize import normalize

# Problem prefixes produced by RepetitionGuard.problems(); verbatim reads filter them out (see
# segments.spoken.verbatim_problems): ENG-030 is about generated RJ talk, not produced copy.
P_SIMILAR = "too similar to a recent RJ line"
P_CATCHPHRASE = "catchphrase "


def is_repetition_problem(problem: str) -> bool:
    return str(problem).startswith((P_SIMILAR, P_CATCHPHRASE))


_WORD = re.compile(r"[^\W_]+(?:['’][^\W_]+)?")


def _words(s: str) -> list[str]:
    return _WORD.findall(normalize(s))


def ngrams(s: str, n: int = 3) -> set[tuple]:
    w = _words(s)
    if not w:
        return set()
    n = max(1, min(n, len(w)))
    return {tuple(w[i:i + n]) for i in range(len(w) - n + 1)}


def ngram_similarity(a: str, b: str, n: int = 3) -> float:
    """Jaccard similarity of word n-grams (n shrinks for very short lines). 1.0 == identical wording."""
    ga, gb = ngrams(a, n), ngrams(b, n)
    if not ga or not gb:
        return 0.0
    return len(ga & gb) / len(ga | gb)


def load_catchphrases(path: Path | str | None = None) -> dict:
    """{phrases: [...], cooldown_minutes, cooldown_items} from content/guardrails/catchphrases.yaml."""
    if path is None:
        from paths import content_dir
        path = content_dir() / "guardrails" / "catchphrases.yaml"
    p = Path(path)
    if not p.exists():
        return {"phrases": [], "cooldown_minutes": 120, "cooldown_items": 8}
    return yaml.safe_load(p.read_text(encoding="utf-8")) or {}


class RepetitionGuard:
    """Thread-safe. Call `problems(text)` before airing and `record(text)` once the line is accepted."""

    def __init__(self, threshold: float = 0.6, history: int = 50, catchphrases=None, cooldown_items: int = 8,
                 cooldown_s: float = 7200.0, n: int = 3, now_fn=time.time):
        self.threshold, self.n, self.now_fn = threshold, n, now_fn
        self.cooldown_items, self.cooldown_s = cooldown_items, cooldown_s
        self.catchphrases = [normalize(c) for c in (catchphrases or []) if str(c).strip()]
        self.lines: deque[str] = deque(maxlen=history)
        self.used: dict[str, tuple[int, float]] = {}   # phrase -> (item index, time) of last use
        self.count = 0
        self.lock = threading.Lock()

    @classmethod
    def from_content(cls, path=None, **kw) -> "RepetitionGuard":
        cfg = load_catchphrases(path)
        return cls(catchphrases=cfg.get("phrases") or [], cooldown_items=int(cfg.get("cooldown_items", 8)),
                   cooldown_s=float(cfg.get("cooldown_minutes", 120)) * 60, **kw)

    def _phrases_in(self, text: str) -> list[str]:
        t = " " + " ".join(_words(text)) + " "
        return [c for c in self.catchphrases if " " + " ".join(_words(c)) + " " in t]

    def problems(self, text: str) -> list[str]:
        out = []
        with self.lock:
            best = max((ngram_similarity(text, old, self.n) for old in self.lines), default=0.0)
            if best > self.threshold:
                out.append(f"{P_SIMILAR} (similarity {best:.2f} > {self.threshold})")
            now = self.now_fn()
            for c in self._phrases_in(text):
                idx, at = self.used.get(c, (None, None))
                if idx is not None and (self.count - idx < self.cooldown_items or now - at < self.cooldown_s):
                    out.append(f"{P_CATCHPHRASE}'{c}' is in cooldown")
        return out

    def record(self, text: str) -> None:
        with self.lock:
            self.count += 1
            self.lines.append(text)
            now = self.now_fn()
            for c in self._phrases_in(text):
                self.used[c] = (self.count, now)

    def seed(self, lines) -> None:
        """Warm the window from persisted history (e.g. recent segments in the Store), oldest first."""
        for line in lines:
            self.record(line)
