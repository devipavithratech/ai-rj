#!/usr/bin/env python3
"""Generate the station's produced assets (ENG-037 / ENG-044 / ENG-031 fallback clips). Idempotent:
existing files are kept, so it is safe to re-run. Everything is synthetic (no copyrighted audio).

  <data>/jingles/station_id_NN.flac         music-only station-ID stingers (~3-4 s)
  <data>/jingles/station_id_voice_NN.flac   voiced ID + stinger            (needs a TTS engine)
  <data>/beds/<mood>_NN.flac                loopable talk beds (45 s)
  <data>/safe/*.flac                        topped up to 20 instrumental filler songs (60-90 s)
  <data>/promos/house_promo_NN.flac         ~20 s house promos over a bed  (needs a TTS engine)
  <data>/fallback/<kind>/NN.wav             generic RJ lines for when live TTS fails (needs TTS)

Usage: python scripts/make_station_assets.py [--data ./data] [--tts auto|edge|espeak|azure|piper|none]
                                             [--station "AI-RJ Radio"]
"""
from __future__ import annotations

import argparse
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "orchestrator"))
from audio import jingles  # noqa: E402
from audio.fx import voice_chain  # noqa: E402
from audio.mix import bed_mix, concat  # noqa: E402
from audio.qa import qa_problems  # noqa: E402

SAFE_TARGET = 20
BED_SECONDS = 45
STINGERS = [(1, 3.0), (2, 3.0), (3, 3.5), (4, 3.0), (5, 4.0), (6, 3.0)]
BEDS = [("warm", 1), ("warm", 2), ("calm", 1), ("calm", 2), ("upbeat", 1), ("upbeat", 2)]
VOICED_IDS = ["You're listening to {station}.", "{station}. Your soundtrack, all day long.",
              "This is {station}, hosted by an AI radio jockey."]
PROMOS = [
    "Got a song stuck in your head? Send us a request or a dedication from the {station} web page, "
    "and we'll try to play it for you. That's {station}, made with you in mind.",
    "Mornings, afternoons, late nights. {station} keeps the music flowing around the clock, with an AI host "
    "who never needs a coffee break. Stay tuned, there's more coming up.",
    "Want to say hello to someone special? Leave a dedication on the {station} web page. Keep it kind, "
    "keep it short, and listen out for your name on air.",
]
FALLBACK_LINES = {
    "link": ["Here's another one we think you'll love.", "Stay with us, more great music coming right up."],
    "break": ["Thanks for listening. Plenty more music on the way, so stay right here.",
              "You're in good company. Let's keep the music going."],
    "station_id": ["You're listening to {station}.", "This is {station}."],
    "generic": ["Stick around, there's more music coming up.", "Good to have you with us. Here's more music."],
}
QA_KIND = {"jingles": "station_id", "promos": "promo", "beds": "music", "safe": "music", "fallback": "voice"}


def done(path: Path) -> bool:
    if path.exists() and path.stat().st_size > 0:
        return True
    path.parent.mkdir(parents=True, exist_ok=True)
    return False


class Voice:
    """Lazy TTS (router + voice chain); disabled after the first total failure so the run stays fast."""

    def __init__(self, mode: str):
        self.mode, self.router, self.ok, self.engines = mode, None, mode != "none", set()

    def render(self, text: str, out: Path, work: Path, *, bed: Path | None = None, emotion: str = "warm",
               pre: float = 0.25, tail: float = 0.4, bed_db: float = -18.0) -> bool:
        if not self.ok:
            return False
        from tts.base import TTSUnavailable, VoiceProfile
        from tts.router import make_router
        if self.router is None:
            self.router = make_router(self.mode, fallback_dir=work / "none")
        try:
            raw, used = self.router.synthesize(text, VoiceProfile("station"), work, emotion=emotion)
        except TTSUnavailable as e:
            print(f"   ! TTS unavailable ({e}); voiced assets will be skipped")
            self.ok = False
            return False
        self.engines.add(used)
        fx = work / "fx.wav"
        voice_chain(raw, fx, target_lufs=-16.0)
        bed_mix(fx, bed, out, pre_roll_s=pre, tail_s=tail, bed_db=bed_db)
        return True


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data", default=str(Path(__file__).resolve().parent.parent / "data"))
    ap.add_argument("--tts", default="auto", choices=["auto", "edge", "espeak", "azure", "piper", "none"])
    ap.add_argument("--station", default="AI-RJ Radio")
    args = ap.parse_args()
    data, st = Path(args.data).resolve(), args.station
    t0, made, skipped = time.time(), [], []
    voice = Voice(args.tts)

    def note(path: Path, created: bool):
        (made if created else skipped).append(path)
        if created:
            print(f"   + {path.relative_to(data)}")

    print("==> jingles (station-ID stingers)")
    for seed, secs in STINGERS:
        out = data / "jingles" / f"station_id_{seed:02d}.flac"
        note(out, not done(out) and bool(jingles.make_stinger(out, seed=seed, seconds=secs)))

    print("==> talk beds")
    for mood, seed in BEDS:
        out = data / "beds" / f"{mood}_{seed:02d}.flac"
        note(out, not done(out) and bool(jingles.make_bed(out, seconds=BED_SECONDS, seed=seed, mood=mood)))

    print(f"==> safe playlist (top up to {SAFE_TARGET})")
    safe = data / "safe"
    safe.mkdir(parents=True, exist_ok=True)
    seed = 100
    while len(list(safe.glob("*.flac"))) < SAFE_TARGET:
        title = jingles.song_name(seed)
        out = safe / f"safe_{seed - 99:02d}_{title.lower().replace(' ', '_')}.flac"
        if not done(out):
            jingles.make_filler_song(out, seed, title=title, artist="AI-RJ House Band")
            note(out, True)
        seed += 1

    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        print("==> voiced station IDs")
        for i, line in enumerate(VOICED_IDS, 1):
            out = data / "jingles" / f"station_id_voice_{i:02d}.flac"
            if done(out):
                note(out, False)
                continue
            if voice.render(line.format(station=st), work / "vid.wav", work, emotion="excited", pre=0.1, tail=0.1):
                concat([work / "vid.wav", data / "jingles" / f"station_id_{i:02d}.flac"], out, crossfade_s=0.15)
                note(out, True)

        print("==> house promos")
        for i, text in enumerate(PROMOS, 1):
            out = data / "promos" / f"house_promo_{i:02d}.flac"
            if done(out):
                note(out, False)
                continue
            bed = data / "beds" / f"{BEDS[(2 * (i - 1)) % len(BEDS)][0]}_01.flac"
            if voice.render(text.format(station=st), out, work, bed=bed, emotion="playful", pre=1.2, tail=2.0):
                note(out, True)

        print("==> generic fallback clips (aired when live TTS fails)")
        for kind, lines in FALLBACK_LINES.items():
            for i, line in enumerate(lines, 1):
                out = data / "fallback" / kind / f"{i:02d}.wav"
                if done(out):
                    note(out, False)
                    continue
                if voice.render(line.format(station=st), out, work):
                    note(out, True)

    if not voice.ok:
        print("   (no TTS engine worked: voiced IDs, promos and fallback clips were skipped; re-run when online)")
    print("==> QA")
    bad = 0
    for path in made:
        kind = QA_KIND.get(path.relative_to(data).parts[0], "music")
        probs = qa_problems(path, kind=kind)
        if probs:
            bad += 1
            print(f"   ! {path.relative_to(data)}: {'; '.join(probs)}")
    print(f"\ncreated {len(made)}, kept {len(skipped)}, QA failures {bad}, "
          f"tts={sorted(voice.engines) or 'none'}, {time.time() - t0:.0f}s")


if __name__ == "__main__":
    main()
