#!/usr/bin/env python3
"""Generate a small synthetic music library (no copyrighted audio) for testing the station.

Creates, under <root>/:
  music/*.flac + *.json   6 tracks, 3 artists x 2 songs (exercises artist-separation rules)
  safe/*.flac             2 filler tracks Liquidsoap plays if the queue ever runs dry
"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import rj_poc as rj  # same directory — no sys.path juggling needed here

TRACKS = [
    # title, artist, bpm, intro_bars, body_bars, transpose, seed
    ("Neon Monsoon",     "The Synthetic Sparrows", 120, 4, 8, 1.000, 7),
    ("Paper Lanterns",   "The Synthetic Sparrows", 110, 4, 8, 1.122, 3),
    ("Midnight Metro",   "Velvet Circuits",        124, 4, 6, 0.891, 11),
    ("Glass Horizons",   "Velvet Circuits",        100, 3, 8, 1.260, 5),
    ("Tidal Static",     "Aria Lumen",             116, 4, 7, 0.794, 13),
    ("Sunday Tangerine", "Aria Lumen",             128, 4, 8, 1.335, 17),
]
SAFE = [("Station Filler One", "AI-RJ Radio", 108, 2, 8, 1.0, 21),
        ("Station Filler Two", "AI-RJ Radio", 118, 2, 8, 1.189, 23)]


def slug(t):
    return "".join(c if c.isalnum() else "_" for c in t.lower()).strip("_")


def to_flac(wav, flac, title, artist):
    subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", str(wav), "-c:a", "flac",
                    "-metadata", f"title={title}", "-metadata", f"artist={artist}", str(flac)], check=True)


def main(root: Path):
    music, safe = root / "music", root / "safe"
    music.mkdir(parents=True, exist_ok=True)
    safe.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        for title, artist, bpm, ib, bb, tr, seed in TRACKS:
            facts = [f"It runs at {bpm} beats per minute.",
                     f"It opens with a {ib}-bar synth intro before the beat drops."]
            wav, meta = tmp / "t.wav", tmp / "t.json"
            m = rj.synth_demo_song(wav, meta, title=title, artist=artist, bpm=bpm, intro_bars=ib,
                                   body_bars=bb, transpose=tr, seed=seed, facts=facts)
            to_flac(wav, music / f"{slug(title)}.flac", title, artist)
            (music / f"{slug(title)}.json").write_text(json.dumps(m, indent=2))
            print(f"  music/{slug(title)}.flac  intro={m['intro_ms']} ms")
        for title, artist, bpm, ib, bb, tr, seed in SAFE:
            wav, meta = tmp / "s.wav", tmp / "s.json"
            rj.synth_demo_song(wav, meta, title=title, artist=artist, bpm=bpm, intro_bars=ib,
                               body_bars=bb, transpose=tr, seed=seed)
            to_flac(wav, safe / f"{slug(title)}.flac", title, artist)
            print(f"  safe/{slug(title)}.flac")


def main_from_cli() -> None:
    """Seed only if the music dir looks empty — safe to run on every container start
    (e.g. as a Kubernetes initContainer) without clobbering a library someone already uploaded."""
    root = Path(sys.argv[1] if len(sys.argv) > 1 else os.environ.get("DATA_DIR", "./data-seed"))
    if (root / "music").exists() and any((root / "music").glob("*.flac")):
        print(f"{root/'music'} already has tracks — skipping demo seed")
        return
    main(root)


if __name__ == "__main__":
    main_from_cli()
