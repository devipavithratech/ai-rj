"""Synthetic station assets (ENG-037 / ENG-044). Everything is generated from sine waves and noise,
so there is no copyrighted audio and no licence to track: station-ID stingers, loopable talk beds
and instrumental filler songs for the safe playlist. All outputs are normalised to -16 LUFS.
"""
from __future__ import annotations

import json
import tempfile
from pathlib import Path

import numpy as np

import rj_poc as rj
from audio.loudness import normalize
from audio.mix import write_wav

SR = rj.SR
A4 = 440.0
# chord progressions as semitone offsets from the root (major key)
PROGRESSIONS = {
    "warm":    [(0, 4, 7), (-3, 0, 4), (-7, -3, 0), (-5, -1, 2)],    # I vi IV V
    "calm":    [(0, 4, 7, 11), (-7, -3, 0, 4), (-3, 0, 4, 7), (-7, -3, 0, 4)],
    "upbeat":  [(0, 4, 7), (-5, -1, 2), (-3, 0, 4), (-7, -3, 0)],    # I V vi IV
}
MOOD_BPM = {"warm": 88, "calm": 70, "upbeat": 112}
WORDS_A = ["Velvet", "Amber", "Silver", "Coral", "Lunar", "Copper", "Indigo", "Jasmine", "Monsoon", "Saffron",
           "Harbour", "Cedar", "Golden", "Marble", "Neon", "Quiet", "Rosewood", "Solar", "Tidal", "Willow"]
WORDS_B = ["Drift", "Avenue", "Morning", "Lanterns", "Skyline", "Breeze", "Echoes", "Garden", "Signal",
           "Horizon", "Ripples", "Parade", "Postcard", "Motion", "Harvest", "Voyage", "Window", "Rooftops"]


def _hz(semitones: float, root: float = A4 / 2) -> float:
    return root * 2 ** (semitones / 12)


def _space(x: np.ndarray, delays_ms=(37, 53, 71, 97), fb: float = 0.35) -> np.ndarray:
    """Cheap room: a few decaying feedback echoes (enough to make a stinger tail sound produced)."""
    out = x.copy()
    for d in delays_ms:
        k = int(SR * d / 1000)
        echo = np.zeros_like(x)
        g = fb
        for rep in range(1, 6):
            if rep * k >= len(x):
                break
            echo[rep * k:] += g * x[: len(x) - rep * k]
            g *= fb
        out += echo / len(delays_ms)
    return out


def _stereo(mono: np.ndarray, haas: int = 25) -> np.ndarray:
    right = np.concatenate([np.zeros(haas), mono[:-haas]])
    return np.stack([mono, right], axis=1)


def _render(buf: np.ndarray, out: Path, lufs: float = rj.FINAL_LUFS, title: str | None = None) -> Path:
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    buf = buf * (0.8 / max(1e-9, float(np.abs(buf).max())))
    with tempfile.TemporaryDirectory() as tmp:
        wav = write_wav(Path(tmp) / "a.wav", _stereo(buf) if buf.ndim == 1 else buf)
        normalize(wav, out, lufs)
    return out


def make_stinger(out: Path, seed: int = 0, seconds: float = 3.0) -> Path:
    """~3 s station-ID logo: noise riser -> rising arpeggio -> sustained chord hit with a room tail."""
    rng = np.random.default_rng(seed)
    n = int(seconds * SR)
    buf = np.zeros(n)
    root = int(rng.integers(-5, 6))
    chord = PROGRESSIONS["upbeat"][int(rng.integers(0, 4))]
    rise = int(0.7 * SR)                                     # filtered-noise whoosh into the hit
    noise = np.cumsum(rng.standard_normal(rise)) * 0.02
    noise = np.diff(noise, prepend=0) * np.linspace(0.05, 1, rise) ** 2 + noise * 0.02
    buf[:rise] += 0.25 * noise / max(1e-9, np.abs(noise).max()) * np.linspace(0, 1, rise)
    arp = [chord[0], chord[1], chord[2], chord[0] + 12] if rng.random() < 0.5 else \
          [chord[2] - 12, chord[0], chord[1], chord[2]]
    step = 0.11 + 0.03 * rng.random()
    t0 = 0.45
    for k, st in enumerate(arp):
        rj._add_note(buf, t0 + k * step, 0.5, _hz(st + root + 12), 0.22, decay=5.0, harmonics=(1, 0.5, 0.2))
    hit = t0 + len(arp) * step
    for st in chord:
        rj._add_note(buf, hit, seconds - hit, _hz(st + root), 0.18, decay=1.6, harmonics=(1, 0.35, 0.12))
        rj._add_note(buf, hit, seconds - hit, _hz(st + root + 12), 0.10, decay=2.2, harmonics=(1, 0.2))
    rj._add_kick(buf, hit, 0.5)
    buf = _space(buf)
    fade = int(0.25 * SR)
    buf[-fade:] *= np.linspace(1, 0, fade)
    return _render(buf, out)


def make_bed(out: Path, seconds: float = 60, seed: int = 0, mood: str = "warm") -> Path:
    """Loopable talk bed: soft pads (+ light hats/kick for 'upbeat'); the end is crossfaded into the start."""
    rng = np.random.default_rng(seed)
    prog = PROGRESSIONS.get(mood, PROGRESSIONS["warm"])
    bpm = MOOD_BPM.get(mood, 88) + int(rng.integers(-4, 5))
    bar = 4 * 60 / bpm
    xfade = 2.0
    n = int((seconds + xfade) * SR)
    buf = np.zeros(n)
    root = int(rng.integers(-4, 4)) - (12 if mood == "calm" else 0)
    for b in range(int(np.ceil((seconds + xfade) / bar))):
        t0 = b * bar
        dur = min(bar * 1.05, seconds + xfade - t0)
        if dur <= 0.05:
            break
        for st in prog[b % len(prog)]:
            rj._add_pad(buf, t0, dur, _hz(st + root), 0.08)
        if mood != "calm":
            for k in range(8):
                rj._add_hat(buf, t0 + k * bar / 8, 0.025 if k % 2 else 0.04, rng)
        if mood == "upbeat":
            for k in (0, 2):
                rj._add_kick(buf, t0 + k * bar / 4, 0.25)
        bass = _hz(prog[b % len(prog)][0] + root - 12)
        rj._add_note(buf, t0, bar * 0.95, bass, 0.12, decay=1.0, harmonics=(1, 0.15))
    body, tail = buf[: int(seconds * SR)].copy(), buf[int(seconds * SR):]
    k = len(tail)
    ramp = np.linspace(0, 1, k)
    body[:k] = body[:k] * ramp + tail * (1 - ramp)          # seamless loop point
    return _render(body, out)


def song_name(seed: int) -> str:
    rng = np.random.default_rng(1000 + seed)
    return f"{WORDS_A[int(rng.integers(len(WORDS_A)))]} {WORDS_B[int(rng.integers(len(WORDS_B)))]}"


def make_filler_song(out: Path, seed: int, *, artist: str = "AI-RJ House Band", title: str | None = None,
                     target_s: float = 75.0) -> dict:
    """60-90 s instrumental for the safe playlist (rj_poc.synth_demo_song with seed-varied tempo/key/length)."""
    rng = np.random.default_rng(seed)
    bpm = int(rng.integers(92, 129))
    bar = 240 / bpm
    total_bars = int(round((target_s + rng.uniform(-12, 12)) / bar))
    intro = int(rng.integers(2, 5))
    title = title or song_name(seed)
    out = Path(out)
    with tempfile.TemporaryDirectory() as tmp:
        wav, meta_p = Path(tmp) / "s.wav", Path(tmp) / "s.json"
        meta = rj.synth_demo_song(wav, meta_p, title=title, artist=artist, bpm=bpm, intro_bars=intro,
                                  body_bars=max(8, total_bars - intro), transpose=float(2 ** (rng.integers(-5, 6) / 12)),
                                  seed=seed, facts=[f"It runs at {bpm} beats per minute."])
        tagged = Path(tmp) / "t.flac"
        normalize(wav, tagged, rj.FINAL_LUFS)
        out.parent.mkdir(parents=True, exist_ok=True)
        rj.ffmpeg("-i", tagged, "-c:a", "flac", "-metadata", f"title={title}", "-metadata", f"artist={artist}",
                  "-metadata", "comment=synthetic, no copyright (AI-RJ)", out)
    meta.update(duration_s=round(rj.duration_s(out), 2), bpm=bpm, licence="synthetic-original")
    return meta


def write_sidecar(meta: dict, path: Path) -> None:
    Path(path).write_text(json.dumps(meta, indent=2), encoding="utf-8")
