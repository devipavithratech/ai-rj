#!/usr/bin/env python3
"""Soak test harness (ENG-049 24 h unattended run, ENG-135 72 h soak).

Two modes:

  --simulate HOURS   Runs the REAL station.Station + playout.Playout (telnet protocol included)
                     against an in-process fake Liquidsoap driven by a simulated clock, with a fake
                     renderer (no LLM/TTS/ffmpeg). Simulated time jumps from track boundary to track
                     boundary, so 72 simulated hours take about a minute. Asserts:
                       * zero buffer underruns (dead air) after the first item starts,
                       * no item vanished without airing, no tick errors,
                       * bounded memory (Python object count growth after warm-up),
                       * DB grows with aired items only (one schedule row per item, not per tick).
                     This proves the orchestrator logic does not leak or drift; it does NOT prove the
                     real LLM/TTS/Liquidsoap/Icecast stack stays up - that is what --stream is for.

  --stream URL --hours H
                     Monitors a live stream: ffmpeg decodes it in rolling windows with `silencedetect`
                     and every window is appended to a JSONL report (silence periods, decode errors,
                     reconnects). Run it from a machine outside the station host (like probe.py).

Examples:
  python tools/soak.py --simulate 72 --report soak_sim.json
  python tools/soak.py --stream http://radio.example:8000/live.mp3 --hours 72 --report soak_live.jsonl
  python tools/soak.py --render --hours 1 --llm template --tts edge --report reports/render_1h.json

  --render [--hours H]
                     ENG-133: the REAL rendering pipeline (create_station: YAML clocks/programs, script
                     writer, TTS router, ffmpeg mixing, guardrails, audio QA) against the same telnet
                     stand-in (SimLiquidsoap), with real file durations. Air time advances by the wall
                     time each render takes (so rendering competes with playback) and jumps to the next
                     track boundary when the buffer is full. Writes JSON + a markdown summary: items,
                     underruns, minimum buffer (AC: never < 60 s), QA failures, total air time.
"""
from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import gc
import json
import logging
import random
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from _common import use_orchestrator

log = logging.getLogger("soak")


# --------------------------------------------------------------------------- #
# Simulation
# --------------------------------------------------------------------------- #

class SimClock:
    def __init__(self):
        self.t = 0.0

    def __call__(self) -> float:
        return self.t


class SimLiquidsoap:
    """Telnet subset (<q>.push / <q>.queue / request.on_air) + playback driven by a simulated clock."""

    def __init__(self, clock: SimClock, durations: dict[str, float], duration_fn=None):
        self.clock, self.durations, self.duration_fn = clock, durations, duration_fn
        self.queue: list[tuple[int, float]] = []         # (rid, duration)
        self.current: tuple[int, float, float] | None = None   # (rid, started_at, duration)
        self.next_rid = 1
        self.started_once = False
        self.underrun_s = 0.0
        self.underruns: list[tuple[float, float]] = []   # (start, seconds)
        self.aired = 0
        self.aired_s = 0.0
        self.unknown_pushes = 0
        self.pushes: list[dict] = []                     # {rid, path, kind, duration_s, queue, at}

    async def handle(self, reader, writer):
        line = (await reader.readline()).decode().strip()
        if ".push " in line:
            m = re.search(r'":(.+)$', line)
            path = m.group(1) if m else ""
            dur = self.durations.get(path)
            if dur is None and self.duration_fn is not None and path:
                try:                                     # --render: real files, probe their length
                    dur = float(self.duration_fn(path))
                    self.durations[path] = dur
                except Exception:
                    dur = None
            if dur is None:
                self.unknown_pushes += 1
                dur = 0.0
            kind = re.search(r'rj_kind="([^"]*)"', line)
            self.pushes.append({"rid": self.next_rid, "path": path, "kind": kind.group(1) if kind else "",
                                "duration_s": round(dur, 2), "queue": line.split(".push", 1)[0],
                                "at": round(self.clock.t, 2)})
            self.queue.append((self.next_rid, dur))
            out = str(self.next_rid)
            self.next_rid += 1
            if self.current is None:
                self._start_next(self.clock.t)
        elif line.endswith(".queue"):
            out = " ".join(str(r) for r, _ in self.queue)
        elif line == "request.on_air":
            out = str(self.current[0]) if self.current else ""
        else:
            out = "ERROR"
        writer.write((out + "\nEND\n").encode())
        await writer.drain()
        writer.close()

    def _start_next(self, at: float) -> None:
        if self.queue:
            rid, dur = self.queue.pop(0)
            self.current = (rid, at, dur)
            self.started_once = True
        else:
            self.current = None

    def next_boundary(self) -> float | None:
        return self.current[1] + self.current[2] if self.current else None

    def buffered(self, t: float | None = None) -> float:
        """Ground truth: seconds of audio left (rest of the item on air + everything queued)."""
        t = self.clock.t if t is None else t
        left = max(0.0, self.current[1] + self.current[2] - t) if self.current else 0.0
        return left + sum(d for _, d in self.queue)

    def advance_to(self, t_new: float) -> None:
        t = self.clock.t
        while self.current and self.current[1] + self.current[2] <= t_new:
            t = self.current[1] + self.current[2]
            self.aired += 1
            self.aired_s += self.current[2]
            self._start_next(t)
        if self.current is None and self.started_once and t_new > t:
            gap = t_new - t
            self.underrun_s += gap
            if self.underruns and abs(self.underruns[-1][0] + self.underruns[-1][1] - t) < 1e-6:
                self.underruns[-1] = (self.underruns[-1][0], self.underruns[-1][1] + gap)
            else:
                self.underruns.append((t, gap))


class SimRenderer:
    """Renderer stand-in: returns synthetic paths with known durations; optional failure injection."""

    def __init__(self, durations: dict[str, float], rng: random.Random, fail_rate: float = 0.0):
        self.durations, self.rng, self.fail_rate = durations, rng, fail_rate
        self.n = 0
        self.failures = 0

    def _path(self, kind: str, dur: float) -> Path:
        self.n += 1
        p = Path(f"/sim/rendered/{self.n}_{kind}.flac")
        self.durations[str(p)] = dur
        return p

    def _maybe_fail(self):
        if self.fail_rate and self.rng.random() < self.fail_rate:
            self.failures += 1
            raise RuntimeError("simulated TTS failure")

    def plain(self, track):
        p = Path(f"/sim/cache/{track.title}.flac")
        self.durations[str(p)] = track.duration_s
        return p, track.duration_s

    def link(self, track, ctx):
        self._maybe_fail()
        return self._path("link", track.duration_s), track.duration_s, {"script": f"Here's {track.title}."}

    def brk(self, ctx):
        self._maybe_fail()
        dur = self.rng.uniform(10, 25)
        return self._path("break", dur), dur, {"script": "It's break time."}

    # Newer Station versions also ask for these; keep them cheap and deterministic.
    def jingle(self):
        return self._path("jingle", 4.0), 4.0

    def spoken(self, kind, ctx, **kw):
        self._maybe_fail()
        dur = self.rng.uniform(15, 45)
        return self._path(kind, dur), dur, {"script": f"A {kind} segment."}

    def show(self, *a, **kw):
        self._maybe_fail()
        return self._path("show", 300.0), 300.0, {"script": "A show block."}

    def generic_fallback(self, kind):
        return None


def sim_library(n_tracks: int = 40, n_artists: int = 10, seed: int = 0):
    use_orchestrator()
    import rj_poc as rj
    rng = random.Random(seed)
    return [rj.Track(f"Track {i:02d}", f"Artist {i % n_artists}", Path(f"/sim/music/t{i:02d}.flac"),
                     rng.choice([0, 3000, 6000, 9000, 12000]), facts=["A synthetic fact."],
                     duration_s=rng.uniform(150, 300)) for i in range(n_tracks)]


async def simulate(hours: float, *, target_buffer_s: float = 600, min_buffer_s: float = 60,
                   pattern: str = "link,plain,break,plain,plain", max_step_s: float = 60.0, fail_rate: float = 0.0,
                   seed: int = 0, max_object_growth: int = 20000, workdir: Path | None = None) -> dict:
    use_orchestrator()
    from library import Clock, Selector, Store
    from playout import Playout
    from station import Config, Station
    from weather import Weather

    clock, durations = SimClock(), {}
    ls = SimLiquidsoap(clock, durations)
    server = await asyncio.start_server(ls.handle, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    rng = random.Random(seed)
    tmp_ctx = tempfile.TemporaryDirectory(ignore_cleanup_errors=True) if workdir is None else None
    data_dir = Path(tmp_ctx.name if tmp_ctx else workdir)
    data_dir.mkdir(parents=True, exist_ok=True)
    cfg = Config(data_dir=data_dir, target_buffer_s=target_buffer_s, min_buffer_s=min_buffer_s,
                 clock_pattern=pattern, music_dir=None)
    start_dt = dt.datetime(2026, 1, 5, 6, 0, 0)
    store = Store(data_dir / "station.db")
    station = Station(cfg, Playout("127.0.0.1", port, clock=clock), Selector(sim_library(seed=seed), rng=rng),
                      store, Clock(pattern.split(",")), SimRenderer(durations, rng, fail_rate),
                      Weather(static="29 degrees and clear"), None,
                      now_fn=lambda: start_dt + dt.timedelta(seconds=clock.t))
    end = hours * 3600
    samples, ticks, pushed, real_t0 = [], 0, 0, time.time()
    next_sample = 0.0
    warmup_objects = None
    low_buffer_events = 0
    try:
        while clock.t < end:
            state = await station.tick()
            ticks += 1
            if state == "filled":
                pushed = store.count()
                continue
            if station.playout.buffered_seconds() < min_buffer_s and ls.started_once:
                low_buffer_events += 1
            if clock.t >= next_sample:
                gc.collect()
                objs = len(gc.get_objects())
                if warmup_objects is None and clock.t >= min(3600.0, end / 4):
                    warmup_objects = objs
                samples.append({"sim_h": round(clock.t / 3600, 2), "objects": objs, "db_rows": store.count(),
                                "pending": len(station.playout.pending),
                                "buffered_s": round(station.playout.buffered_seconds(), 1),
                                "underrun_s": round(ls.underrun_s, 2)})
                next_sample += 3600
            nb = ls.next_boundary()
            step = max_step_s if nb is None else max(1e-3, min(max_step_s, nb - clock.t))
            ls.advance_to(clock.t + step)
            clock.t += step
        rows = store.count() if hasattr(store, "count") else _count_rows(data_dir / "station.db")
    finally:
        server.close()
        station.close()
    db_bytes = (data_dir / "station.db").stat().st_size
    gc.collect()
    final_objects = len(gc.get_objects())
    growth = final_objects - (warmup_objects or final_objects)
    checks = {
        "zero_underruns": ls.underrun_s == 0,
        "no_vanished_items": station.playout.vanished_total == 0,
        "no_tick_errors": station.errors == fail_rate_errors(station, fail_rate),
        "no_unknown_pushes": ls.unknown_pushes == 0,
        "bounded_memory": growth <= max_object_growth,
        "db_rows_match_items": rows == ls.next_rid - 1,
        "pending_bounded": len(station.playout.pending) <= 50,
    }
    report = {
        "mode": "simulate", "sim_hours": hours, "real_seconds": round(time.time() - real_t0, 2), "ticks": ticks,
        "items_pushed": ls.next_rid - 1, "items_aired": ls.aired, "underrun_s": round(ls.underrun_s, 3),
        "underruns": ls.underruns[:20], "low_buffer_events": low_buffer_events,
        "vanished": station.playout.vanished_total, "render_failures_injected": station.renderer.failures,
        "station_errors": station.errors, "object_growth_after_warmup": growth, "db_rows": rows,
        "db_bytes": db_bytes, "db_bytes_per_row": round(db_bytes / max(1, rows), 1),
        "db_rows_per_hour": round(rows / max(hours, 1e-9), 1),
        "projected_db_mb_per_year_rough": round(db_bytes / max(hours, 1e-9) * 24 * 365 / 1e6, 1),
        "samples": samples, "checks": checks, "pass": all(checks.values()),
    }
    if tmp_ctx:
        tmp_ctx.cleanup()
    return report


# --------------------------------------------------------------------------- #
# Render mode (ENG-133): the full rendering pipeline, headless, with a fast clock
# --------------------------------------------------------------------------- #

ASSET_DIRS = ("jingles", "beds", "fallback", "promos", "safe")


def _prepare_workdir(workdir: Path, assets_from: Path) -> None:
    import shutil
    for sub in ASSET_DIRS:
        src, dst = assets_from / sub, workdir / sub
        if src.is_dir() and not dst.exists():
            shutil.copytree(src, dst)


def qa_pushed(pushes: list[dict], qa_fn=None) -> list[dict]:
    """Audio QA (audio.qa.qa_problems) over every distinct file that went to air. Songs are QA'd as
    'song' (long silences allowed); other kinds use the station's rj_kind."""
    if qa_fn is None:
        use_orchestrator()
        from audio.qa import qa_problems as qa_fn
    seen, out = set(), []
    for p in pushes:
        if not p["path"] or p["path"] in seen:
            continue
        seen.add(p["path"])
        kind = "song" if p["kind"] in ("plain", "song", "music") else p["kind"]
        try:
            problems = qa_fn(Path(p["path"]), kind=kind)
        except Exception as e:                       # unreadable file = QA failure, not a crash
            problems = [f"QA error: {type(e).__name__}: {e}"]
        out.append({"path": p["path"], "kind": p["kind"], "duration_s": p["duration_s"], "problems": problems})
    return out


async def render_soak(hours: float, *, llm: str = "template", tts: str = "edge", workdir: Path | None = None,
                      target_buffer_s: float = 600, min_buffer_s: float = 60, clock_scale: float = 1.0,
                      max_step_s: float = 60.0, qa: bool = True, music_dir: Path | None = None,
                      content_dir: Path | None = None, assets_from: Path | None = None,
                      weather_text: str = "29 degrees and clear", start: dt.datetime | None = None,
                      progress=None, station_factory=None) -> dict:
    """Run the REAL station (create_station: YAML clocks, programs, script writer, TTS router, mixing,
    guardrails, audio QA hook) against SimLiquidsoap, i.e. the telnet stand-in also used by --simulate,
    with real files whose length is probed with ffprobe.

    Clock model ("fast clock"): simulated air time advances by the WALL time each tick takes
    (x clock_scale), so rendering competes with playback exactly as on air; when the station is idle
    (buffer >= target) the clock jumps to the next track boundary. Before air starts the clock is frozen
    until the buffer first reaches target (prefill, like starting the station ahead of air time);
    buffer minima and underruns are counted from then on.
    """
    use_orchestrator()
    import rj_poc as rj
    from playout import Playout
    from station import Config, create_station

    clock, durations = SimClock(), {}
    ls = SimLiquidsoap(clock, durations, duration_fn=rj.duration_s)
    server = await asyncio.start_server(ls.handle, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    tmp_ctx = tempfile.TemporaryDirectory(ignore_cleanup_errors=True) if workdir is None else None
    data_dir = Path(tmp_ctx.name if tmp_ctx else workdir)
    data_dir.mkdir(parents=True, exist_ok=True)
    from _common import DEMO_MUSIC_DIR, POC_DIR
    _prepare_workdir(data_dir, assets_from or POC_DIR / "data")
    cfg = Config(data_dir=data_dir, music_dir=music_dir or DEMO_MUSIC_DIR, content_dir=content_dir or POC_DIR / "content",
                 ls_host="127.0.0.1", ls_port=port, target_buffer_s=target_buffer_s, min_buffer_s=min_buffer_s,
                 llm=llm, tts=tts, weather_text=weather_text)
    start_dt = start or dt.datetime(2026, 1, 5, 6, 0, 0)
    station = (station_factory or create_station)(cfg)
    station.playout = Playout("127.0.0.1", port, clock=clock)
    station.playout.on_start, station.playout.on_end = getattr(station, "_on_air", None), getattr(station, "_off_air", None)
    station.now_fn = lambda: start_dt + dt.timedelta(seconds=clock.t)

    end = hours * 3600
    on_air = False
    prefill_wall_s = None
    real_t0 = time.time()
    ticks, tick_errors = 0, 0
    min_buf, min_buf_at = float("inf"), None
    low_buffer_events, render_wall = 0, []
    buffer_trace = []
    next_trace = 0.0

    def advance(step: float) -> None:
        nonlocal min_buf, min_buf_at
        # the buffer is lowest just before the clock jump ends: sample at the destination
        t_new = clock.t + step
        ls.advance_to(t_new)
        clock.t = t_new
        b = ls.buffered()
        if b < min_buf:
            min_buf, min_buf_at = b, round(clock.t, 1)

    try:
        while clock.t < end:
            t0 = time.perf_counter()
            try:
                state = await station.tick()
            except Exception:
                tick_errors += 1
                log.exception("tick failed")
                state = "error"
            wall = time.perf_counter() - t0
            ticks += 1
            if state == "filled":
                render_wall.append(wall)
            if not on_air:
                if ls.buffered() >= target_buffer_s or (state == "idle"):
                    on_air, prefill_wall_s = True, round(time.time() - real_t0, 1)
                    min_buf = ls.buffered()
                continue
            advance(wall * clock_scale)
            if ls.buffered() < min_buffer_s:
                low_buffer_events += 1
            if clock.t >= next_trace:
                buffer_trace.append({"air_min": round(clock.t / 60, 1), "buffered_s": round(ls.buffered(), 1),
                                     "wall_s": round(time.time() - real_t0, 1)})
                next_trace += 300
                if progress:
                    progress(buffer_trace[-1])
            if state in ("idle", "held"):
                nb = ls.next_boundary()
                step = max_step_s if nb is None else max(1e-3, min(max_step_s, nb - clock.t))
                advance(min(step, max(0.0, end - clock.t)) or 1e-3)
    finally:
        server.close()
        close = getattr(getattr(station.renderer, "llm", None), "close", None)
        if close:
            close()
        station.close()

    qa_rows = qa_pushed(ls.pushes) if qa else []
    qa_fail = [r for r in qa_rows if r["problems"]]
    kinds = {}
    for p in ls.pushes:
        k = kinds.setdefault(p["kind"] or "?", {"n": 0, "seconds": 0.0})
        k["n"] += 1
        k["seconds"] = round(k["seconds"] + p["duration_s"], 1)
    spoken = [p for p in ls.pushes if p["kind"] not in ("plain", "song", "music")]
    checks = {
        "air_time_reached": clock.t >= end,
        "zero_underruns": ls.underrun_s == 0,
        "buffer_never_below_min": min_buf >= min_buffer_s,
        "no_tick_errors": tick_errors == 0,
        "no_unknown_pushes": ls.unknown_pushes == 0,
        "no_vanished_items": station.playout.vanished_total == 0,
        "spoken_items_rendered": len(spoken) > 0,
        "qa_all_pass": not qa_fail,
    }
    report = {
        "mode": "render", "air_hours": hours, "llm": llm, "tts": tts, "clock_scale": clock_scale,
        "target_buffer_s": target_buffer_s, "min_buffer_s": min_buffer_s,
        "started_air_at": start_dt.isoformat(), "real_seconds": round(time.time() - real_t0, 1),
        "prefill_real_seconds": prefill_wall_s, "ticks": ticks, "tick_errors": tick_errors,
        "station_errors": station.errors, "template_fallbacks": getattr(station, "template_fallbacks", None),
        "station_qa_gate_failures": getattr(station, "qa_failures", None),
        "rendered_by_kind": dict(getattr(station, "rendered_by_kind", {})),
        "items_pushed": len(ls.pushes), "items_aired": ls.aired, "air_time_s": round(clock.t, 1),
        "aired_audio_s": round(ls.aired_s, 1), "items_by_kind": kinds,
        "underrun_s": round(ls.underrun_s, 3), "underruns": ls.underruns[:20],
        "min_buffer_s_observed": round(min_buf, 1) if min_buf != float("inf") else None,
        "min_buffer_at_air_s": min_buf_at, "low_buffer_events": low_buffer_events,
        "render_tick_wall_s": {"n": len(render_wall), "p50": round(percentile(render_wall, 50), 2) if render_wall else None,
                               "p95": round(percentile(render_wall, 95), 2) if render_wall else None,
                               "max": round(max(render_wall), 2) if render_wall else None},
        "qa_checked": len(qa_rows), "qa_failures": qa_fail, "buffer_trace": buffer_trace,
        "pushes": ls.pushes, "checks": checks, "pass": all(checks.values()),
    }
    if tmp_ctx:
        tmp_ctx.cleanup()
    return report


def format_render_report(rep: dict) -> str:
    """Markdown summary of a --render run."""
    lines = [f"# Render soak (ENG-133): {rep['air_hours']:g} h of air time", "",
             f"- writer `{rep['llm']}`, TTS `{rep['tts']}`, clock scale {rep['clock_scale']:g}, "
             f"target buffer {rep['target_buffer_s']:g}s, min {rep['min_buffer_s']:g}s",
             f"- real time {rep['real_seconds']:.0f}s (prefill {rep['prefill_real_seconds']}s), ticks {rep['ticks']}",
             f"- items pushed {rep['items_pushed']}, aired {rep['items_aired']}, air time {rep['air_time_s']:.0f}s",
             f"- underruns {rep['underrun_s']}s, min buffer {rep['min_buffer_s_observed']}s "
             f"(at {rep['min_buffer_at_air_s']}s), low-buffer events {rep['low_buffer_events']}",
             f"- render ticks: {rep['render_tick_wall_s']}",
             f"- station errors {rep['station_errors']}, template fallbacks {rep['template_fallbacks']}, "
             f"station QA-gate failures {rep.get('station_qa_gate_failures')}, "
             f"QA checked {rep['qa_checked']}, QA failures {len(rep['qa_failures'])}", "",
             "| kind | items | seconds |", "|---|---:|---:|"]
    lines += [f"| {k} | {v['n']} | {v['seconds']} |" for k, v in sorted(rep["items_by_kind"].items())]
    lines += ["", "| check | result |", "|---|---|"]
    lines += [f"| {k} | {'PASS' if v else 'FAIL'} |" for k, v in rep["checks"].items()]
    if rep["qa_failures"]:
        lines += ["", "QA failures:", ""] + [f"- `{Path(r['path']).name}` ({r['kind']}): {'; '.join(r['problems'])}"
                                             for r in rep["qa_failures"][:30]]
    lines += ["", f"Overall: **{'PASS' if rep['pass'] else 'FAIL'}**", ""]
    return "\n".join(lines)


def percentile(values, p):
    from _common import percentile as _p
    return _p(values, p)


def fail_rate_errors(station, fail_rate: float) -> int:
    """Injected render failures are counted in station.errors by design (they degrade to plain songs)."""
    return station.renderer.failures if fail_rate else 0


def _count_rows(db: Path) -> int:
    import sqlite3
    con = sqlite3.connect(str(db))
    try:
        return con.execute("select count(*) from schedule").fetchone()[0]
    finally:
        con.close()


# --------------------------------------------------------------------------- #
# Live stream monitor
# --------------------------------------------------------------------------- #

_SIL_START = re.compile(r"silence_start:\s*(-?\d+(?:\.\d+)?)")
_SIL_END = re.compile(r"silence_end:\s*(-?\d+(?:\.\d+)?)\s*\|\s*silence_duration:\s*(\d+(?:\.\d+)?)")


def parse_silencedetect(stderr: str, window_s: float) -> list[dict]:
    """[(start, duration)] from ffmpeg silencedetect output; an unterminated silence runs to window end."""
    out, open_start = [], None
    for line in stderr.splitlines():
        m = _SIL_START.search(line)
        if m:
            open_start = max(0.0, float(m.group(1)))
            continue
        m = _SIL_END.search(line)
        if m:
            dur = float(m.group(2))
            out.append({"start": round(float(m.group(1)) - dur, 2), "duration": round(dur, 2)})
            open_start = None
    if open_start is not None:
        out.append({"start": round(open_start, 2), "duration": round(max(0.0, window_s - open_start), 2),
                    "open": True})
    return out


def monitor_window(url: str, window_s: float, *, noise_db: float = -50, min_silence_s: float = 2.0,
                   timeout_pad_s: float = 30) -> dict:
    cmd = ["ffmpeg", "-hide_banner", "-nostats", "-loglevel", "info", "-rw_timeout", "15000000", "-i", url,
           "-t", str(window_s), "-af", f"silencedetect=noise={noise_db}dB:d={min_silence_s}", "-f", "null", "-"]
    if not url.startswith(("http://", "https://", "rtmp://", "srt://")):
        cmd.remove("-rw_timeout"); cmd.remove("15000000")
    t0 = time.time()
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=window_s + timeout_pad_s)
        stderr, rc = p.stderr, p.returncode
    except subprocess.TimeoutExpired as e:
        stderr, rc = (e.stderr or b"").decode(errors="replace") if isinstance(e.stderr, bytes) else (e.stderr or ""), -1
    elapsed = time.time() - t0
    decoded = re.findall(r"time=(\d+):(\d+):(\d+(?:\.\d+)?)", stderr)
    silences = parse_silencedetect(stderr, window_s)
    err = None if rc == 0 else (stderr.strip().splitlines() or ["ffmpeg failed"])[-1][-300:]
    return {"at": dt.datetime.now().isoformat(timespec="seconds"), "window_s": window_s,
            "elapsed_s": round(elapsed, 1), "returncode": rc, "error": err, "silences": silences,
            "silent_s": round(sum(s["duration"] for s in silences), 2),
            "decoded": bool(decoded) or rc == 0,
            "ok": rc == 0 and not silences}


def monitor(url: str, hours: float, report: Path, *, window_s: float = 60, noise_db: float = -50,
            min_silence_s: float = 2.0, max_windows: int | None = None) -> dict:
    end = time.time() + hours * 3600
    n = bad = 0
    total_silence = 0.0
    report.parent.mkdir(parents=True, exist_ok=True)
    with open(report, "a", encoding="utf-8") as fh:
        while time.time() < end and (max_windows is None or n < max_windows):
            w = monitor_window(url, window_s, noise_db=noise_db, min_silence_s=min_silence_s)
            n += 1
            bad += not w["ok"]
            total_silence += w["silent_s"]
            fh.write(json.dumps(w) + "\n")
            fh.flush()
            if w["error"]:
                log.error("window %d: %s", n, w["error"])
                time.sleep(min(10, window_s / 6))        # back off before reconnecting
            elif w["silences"]:
                log.warning("window %d: %.1fs of silence", n, w["silent_s"])
    return {"mode": "stream", "url": url, "windows": n, "bad_windows": bad, "silent_s": round(total_silence, 2),
            "pass": n > 0 and bad == 0}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--simulate", type=float, metavar="HOURS")
    g.add_argument("--stream", metavar="URL")
    g.add_argument("--render", action="store_true", help="full rendering pipeline, fast clock (ENG-133)")
    ap.add_argument("--hours", type=float, default=None, help="duration for --stream (default 24) / --render air time (default 1)")
    ap.add_argument("--llm", default="template", help="--render script writer: template|ollama|anthropic|auto")
    ap.add_argument("--tts", default="edge", help="--render TTS mode: edge|espeak|azure|auto ...")
    ap.add_argument("--clock-scale", type=float, default=1.0,
                    help="--render: simulated air seconds per wall second of rendering (1 = renders compete with playback in real time)")
    ap.add_argument("--min-buffer", type=float, default=60.0)
    ap.add_argument("--workdir", type=Path, help="--render: keep rendered files here (default: temp dir)")
    ap.add_argument("--no-qa", action="store_true", help="--render: skip the audio QA pass at the end")
    ap.add_argument("--window", type=float, default=60.0, help="--stream window seconds")
    ap.add_argument("--noise-db", type=float, default=-50.0)
    ap.add_argument("--min-silence", type=float, default=2.0)
    ap.add_argument("--target-buffer", type=float, default=600.0)
    ap.add_argument("--fail-rate", type=float, default=0.0, help="--simulate: inject render failures")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--report", type=Path)
    ap.add_argument("-v", "--verbose", action="store_true")
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO if a.verbose else logging.WARNING, stream=sys.stdout,
                        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    if not a.verbose:
        logging.getLogger("station").setLevel(logging.CRITICAL)   # injected failures are in the report
    if a.simulate is not None:
        rep = asyncio.run(simulate(a.simulate, target_buffer_s=a.target_buffer, fail_rate=a.fail_rate, seed=a.seed))
        out = json.dumps(rep, indent=2)
        if a.report:
            a.report.write_text(out, encoding="utf-8")
        print(out if a.verbose or not a.report else json.dumps({k: rep[k] for k in
              ("sim_hours", "real_seconds", "items_aired", "underrun_s", "checks", "pass")}, indent=2))
    elif a.render:
        progress = lambda row: print(f"air {row['air_min']:6.1f} min | buffered {row['buffered_s']:7.1f}s | "
                                     f"wall {row['wall_s']:7.1f}s", flush=True)
        rep = asyncio.run(render_soak(a.hours or 1.0, llm=a.llm, tts=a.tts, workdir=a.workdir,
                                      target_buffer_s=a.target_buffer, min_buffer_s=a.min_buffer,
                                      clock_scale=a.clock_scale, qa=not a.no_qa, progress=progress))
        if a.report:
            a.report.parent.mkdir(parents=True, exist_ok=True)
            a.report.write_text(json.dumps(rep, indent=2, default=str), encoding="utf-8")
            a.report.with_suffix(".md").write_text(format_render_report(rep), encoding="utf-8")
        print(format_render_report(rep))
    else:
        rep = monitor(a.stream, a.hours or 24.0, a.report or Path("soak_stream.jsonl"), window_s=a.window,
                      noise_db=a.noise_db, min_silence_s=a.min_silence)
        print(json.dumps(rep, indent=2))
    return 0 if rep["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
