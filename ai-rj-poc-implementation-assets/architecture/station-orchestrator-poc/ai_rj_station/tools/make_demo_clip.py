#!/usr/bin/env python3
"""Render a ~10-minute demo clip offline (ENG-016 Phase 0 exit).

Runs the same per-slot renderers the station uses (rj_poc.render_link / render_break / normalize)
over the demo library, following a clock pattern, and concatenates everything with ffmpeg into one
file plus a cue sheet (what played when, and every RJ line) for stakeholder review.

  python tools/make_demo_clip.py --minutes 10 --out demo/demo_10min.mp3
  python tools/make_demo_clip.py --music /path/to/licensed/tracks --llm anthropic --voice ta-IN-PallaviNeural

Defaults: offline template LLM (--llm auto/anthropic for real scripts), TTS auto (edge-tts, then
espeak-ng). A working TTS engine is REQUIRED - the tool checks first and exits with code 2 and a
clear message if none works (edge-tts needs internet; espeak-ng must be installed).
Demo library = synthetic, copyright-free songs in data/music (scripts/make_demo_library.py).
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import random
import shutil
import sys
import tempfile
import time
from pathlib import Path

from _common import DEMO_MUSIC_DIR, use_orchestrator

use_orchestrator()
import rj_poc as rj  # noqa: E402

BREAK_EST_S = 12.0


class NoTTS(RuntimeError):
    pass


def check_tts(engine: str, voice: str, work: Path) -> str:
    """Synthesize a test phrase; returns the engine used or raises NoTTS with a helpful message."""
    try:
        _, used = rj.synthesize("Testing, one two three.", engine, voice, work)
        return used
    except Exception as e:
        raise NoTTS(
            f"No working TTS engine for --tts {engine} ({type(e).__name__}: {str(e)[:200]}).\n"
            "  * edge-tts: pip install edge-tts, and the machine needs internet access\n"
            "  * espeak-ng: install it (apt install espeak-ng / brew install espeak-ng / Windows installer)\n"
            "The demo clip needs a real voice - it cannot be rendered without one.") from e


def load_library(music_dir: Path) -> list:
    tracks = []
    for p in sorted(Path(music_dir).glob("*")):
        if p.suffix.lower() in (".flac", ".wav", ".mp3") and p.with_suffix(".json").exists():
            t = rj.load_track(p, p.with_suffix(".json"))
            t.duration_s = rj.duration_s(p)          # probe: sidecar values can be stale
            tracks.append(t)
    return tracks


def plan_sequence(tracks: list, minutes: float, pattern: list[str], rng: random.Random) -> list[tuple[str, object]]:
    """Clock slots until the estimated length reaches `minutes`. No song repeats until all have played,
    links only on songs with an intro long enough to talk over."""
    if not tracks:
        raise LookupError("music library is empty")
    target, est, out, i = minutes * 60, 0.0, [], 0
    pool: list = []
    last = None
    while est < target:
        kind = pattern[i % len(pattern)]
        i += 1
        if not pool:
            pool = [t for t in tracks if t is not last] or list(tracks)
            rng.shuffle(pool)
        if kind == "link":
            cand = [t for t in pool if t.intro_ms >= 4000]
            if not cand:
                kind = "break"
        track = (cand[0] if kind == "link" else pool[0])
        pool.remove(track)
        last = track
        out.append((kind, track))
        est += track.duration_s + (BREAK_EST_S if kind == "break" else 0)
    return out


def concat(parts: list[Path], out: Path) -> float:
    """Concatenate audio files (same rate) into out (.mp3 or .flac/.wav by suffix); returns duration."""
    out.parent.mkdir(parents=True, exist_ok=True)
    codec = (["-c:a", "libmp3lame", "-b:a", "192k"] if out.suffix == ".mp3" else
             ["-c:a", "flac"] if out.suffix == ".flac" else ["-c:a", "pcm_s16le"])
    with tempfile.TemporaryDirectory() as tmp:
        # The concat demuxer mis-times inputs whose stream parameters differ (mono vs stereo, flac
        # frame sizes), so every part is first decoded to identical 44.1 kHz stereo s16 WAV.
        wavs = []
        for i, p in enumerate(parts):
            w = Path(tmp) / f"{i:04d}.wav"
            rj.ffmpeg("-i", p, "-ar", rj.SR, "-ac", 2, "-c:a", "pcm_s16le", w)
            wavs.append(w)
        lst = Path(tmp) / "list.txt"
        lst.write_text("".join(f"file '{w.as_posix()}'\n" for w in wavs), encoding="utf-8")
        rj.ffmpeg("-f", "concat", "-safe", "0", "-i", lst, "-ar", rj.SR, "-ac", 2, *codec,
                  "-metadata", "comment=AI-RJ demo clip (synthetic music, AI host)", out)
    return rj.duration_s(out)


def render(plan, out: Path, *, llm, engine: str, voice: str, start: dt.datetime, weather: str | None,
           dedication=None, log=print) -> dict:
    cues, parts, recent = [], [], []
    t = 0.0
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        for n, (kind, track) in enumerate(plan):
            air = start + dt.timedelta(seconds=t)
            ded = dedication if (dedication and kind == "break" and not any(c.get("dedication") for c in cues)) else None
            ctx = rj.build_context(track, air, weather, ded, recent)
            work = tmp / f"w{n}"
            if kind == "link":
                dst = tmp / f"{n:03d}_link.flac"
                rep, _ = rj.render_link(track, ctx, llm, engine, voice, work, dst, log=lambda *_: None)
                recent.append(rep["script"])
                items = [("link", dst, track.title, rep["script"], rep.get("tts_engine"))]
            else:
                items = []
                if kind == "break":
                    bdst = tmp / f"{n:03d}_break.flac"
                    rep = rj.render_break(ctx, llm, engine, voice, work, bdst, log=lambda *_: None)
                    recent.append(rep["script"])
                    items.append(("break", bdst, "RJ break", rep["script"], rep.get("tts_engine")))
                sdst = tmp / f"{n:03d}_song.flac"
                rj.normalize_music(track.path, sdst, lufs=rj.FINAL_LUFS)
                items.append(("plain", sdst, track.title, None, None))
            for k, path, title, script, tts in items:
                d = rj.duration_s(path)
                cue = {"at": time.strftime("%M:%S", time.gmtime(t)), "air_time": air.strftime("%H:%M"), "kind": k,
                       "title": title, "artist": track.artist if k != "break" else "", "seconds": round(d, 1)}
                if script:
                    cue.update(script=script, tts=tts)
                if ded and k == "break":
                    cue["dedication"] = True
                cues.append(cue)
                parts.append(path)
                t += d
                air = start + dt.timedelta(seconds=t)
            log(f"   {cues[-1]['at']}  {kind:5s} {track.title}")
        total = concat(parts, out)
    sheet = {"file": str(out), "duration_s": round(total, 1), "llm": getattr(llm, "name", "?"), "tts": engine,
             "voice": voice, "rendered_at": dt.datetime.now().isoformat(timespec="seconds"), "cues": cues}
    out.with_suffix(".cues.json").write_text(json.dumps(sheet, indent=2, ensure_ascii=False), encoding="utf-8")
    return sheet


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--minutes", type=float, default=10.0)
    ap.add_argument("--out", type=Path, default=Path("demo_10min.mp3"))
    ap.add_argument("--music", type=Path, default=DEMO_MUSIC_DIR)
    ap.add_argument("--pattern", default="link,plain,break,plain")
    ap.add_argument("--llm", choices=["template", "auto", "anthropic"], default="template")
    ap.add_argument("--tts", choices=["auto", "edge", "espeak"], default="auto")
    ap.add_argument("--voice", default="en-IN-NeerjaNeural")
    ap.add_argument("--language", default="English")
    ap.add_argument("--start", default="07:30", help="simulated on-air start time HH:MM")
    ap.add_argument("--weather", default="29 degrees and partly cloudy")
    ap.add_argument("--no-dedication", action="store_true")
    ap.add_argument("--seed", type=int, default=7)
    a = ap.parse_args(argv)
    if not shutil.which("ffmpeg"):
        print("ffmpeg is required (and ffprobe).", file=sys.stderr)
        return 2
    tracks = load_library(a.music)
    if not tracks:
        print(f"No tracks with .json sidecars in {a.music}. Run scripts/make_demo_library.py first.", file=sys.stderr)
        return 2
    with tempfile.TemporaryDirectory() as tmp:
        try:
            used = check_tts(a.tts, a.voice, Path(tmp))
        except NoTTS as e:
            print(f"ERROR: {e}", file=sys.stderr)
            return 2
    print(f"TTS ok ({used}); {len(tracks)} tracks; target {a.minutes} min")
    plan = plan_sequence(tracks, a.minutes, [s.strip() for s in a.pattern.split(",")], random.Random(a.seed))
    hh, mm = map(int, a.start.split(":"))
    start = dt.datetime.now().replace(hour=hh, minute=mm, second=0, microsecond=0)
    llm = rj.TemplateLLM() if a.llm == "template" else rj.make_llm(a.llm, a.language)
    sheet = render(plan, a.out, llm=llm, engine=a.tts, voice=a.voice, start=start, weather=a.weather or None,
                   dedication=None if a.no_dedication else ("Priya", "Happy birthday Anna!"))
    print(f"\n{a.out}  {sheet['duration_s'] / 60:.1f} min, {len(sheet['cues'])} items; cue sheet -> "
          f"{a.out.with_suffix('.cues.json')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
