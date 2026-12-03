"""Rolling LLM / TTS call statistics for the metrics the plan names (ENG-063/064):
llm_latency_p95, tts_latency_p95, llm_error_rate, tts_error_rate.

The orchestrator wraps its script writer's generate() and the TTS router's synthesize() on the
instance (identity, isinstance and every other attribute stay as they were), keeps the last
WINDOW_S seconds of calls in memory and writes snapshot() into status.json; the API exports it
(api/api_metrics.py). Nothing here can break a render: recording errors are swallowed.

What counts:
- LLM: one call = one generate() attempt (generate_script retries up to 3 times). An exception
  (network error, timeout, bad JSON from the adapter) is an error. Guardrail rejections of a
  well-formed reply are not LLM errors (they show up as template fallbacks).
- TTS: one call = one router.synthesize(). Every engine in the chain that was tried and raised
  (5xx, timeout, DNS, empty audio) counts as one failed attempt, even when a later engine
  saved the line; the call itself counts as one success unless the whole chain failed.
  error_rate = failed attempts / (failed attempts + successful calls). Engines that are simply
  not configured / unavailable on this host, or refused for consent, are not errors.
In RENDER_MODE=queue the renders run in the worker process, so these numbers stay empty there.
"""
from __future__ import annotations

import functools
import threading
import time
from collections import deque

WINDOW_S = 900.0          # 15 min: long enough for a stable p95, short enough to clear after an incident
_NOT_ERRORS = ("not configured", "unavailable", "consent")


class CallWindow:
    def __init__(self, window_s: float = WINDOW_S, clock=time.time):
        self.window_s, self.clock = window_s, clock
        self._calls: deque = deque()          # (t, seconds, ok)
        self._failed: deque = deque()         # t of failed attempts that did not end the call
        self._lock = threading.Lock()
        self.total = 0
        self.errors_total = 0

    def record(self, seconds: float, ok: bool, failed_attempts: int = 0) -> None:
        now = self.clock()
        with self._lock:
            self._calls.append((now, float(seconds), bool(ok)))
            for _ in range(max(0, failed_attempts)):
                self._failed.append(now)
            self.total += 1
            self.errors_total += (0 if ok else 1) + max(0, failed_attempts)
            self._trim(now)

    def _trim(self, now: float) -> None:
        cut = now - self.window_s
        while self._calls and self._calls[0][0] < cut:
            self._calls.popleft()
        while self._failed and self._failed[0] < cut:
            self._failed.popleft()

    def snapshot(self) -> dict:
        with self._lock:
            self._trim(self.clock())
            calls = list(self._calls)
            failed = len(self._failed)
        n = len(calls)
        errors = sum(1 for _, _, ok in calls if not ok) + failed
        ok = sum(1 for _, _, ok in calls if ok)
        out = {"window_s": self.window_s, "calls": n, "errors": errors,
               "calls_total": self.total, "errors_total": self.errors_total}
        if n:
            lat = sorted(s for _, s, _ in calls)
            out["p95_s"] = round(lat[min(n - 1, int(0.95 * n + 0.999999) - 1)], 3)    # nearest-rank p95
            out["p50_s"] = round(lat[(n - 1) // 2], 3)
            out["error_rate"] = round(errors / (errors + ok), 4) if errors + ok else 0.0
        return out


STATS = {"llm": CallWindow(), "tts": CallWindow()}


def snapshot() -> dict:
    return {k: w.snapshot() for k, w in STATS.items()}


def _failed_attempts(obj) -> int:
    """Engines the TTS router tried that raised, from router.last["errors"] ("name: Exc: msg")."""
    try:
        errs = (getattr(obj, "last", None) or {}).get("errors") or []
        return sum(1 for e in errs if not any(s in str(e) for s in _NOT_ERRORS))
    except Exception:
        return 0


def instrument(obj, method: str, kind: str, *, attempts_from_last: bool = False):
    """Replace obj.<method> (on the instance) by a timed wrapper feeding STATS[kind]. Idempotent."""
    if obj is None or not hasattr(obj, method):
        return obj
    fn = getattr(obj, method)
    if getattr(fn, "_airj_instrumented", False):
        return obj
    window = STATS[kind]

    @functools.wraps(fn)
    def wrapper(*a, **kw):
        t0 = time.monotonic()
        try:
            out = fn(*a, **kw)
        except BaseException:
            try:
                window.record(time.monotonic() - t0, False,
                              max(0, _failed_attempts(obj) - 1) if attempts_from_last else 0)
            except Exception:
                pass
            raise
        try:
            window.record(time.monotonic() - t0, True, _failed_attempts(obj) if attempts_from_last else 0)
        except Exception:
            pass
        return out

    wrapper._airj_instrumented = True
    try:
        setattr(obj, method, wrapper)
    except (AttributeError, TypeError):      # slotted / frozen objects: leave them uninstrumented
        pass
    return obj


def instrument_llm(llm):
    return instrument(llm, "generate", "llm")


def instrument_tts(router):
    return instrument(router, "synthesize", "tts", attempts_from_last=True)
