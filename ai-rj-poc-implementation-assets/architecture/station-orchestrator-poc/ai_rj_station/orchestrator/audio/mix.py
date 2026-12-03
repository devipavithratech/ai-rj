"""Mixing helpers: voice over a music bed, concatenation, padding.

bed_mix builds the bed's gain envelope in numpy (bed up in the pre-roll, ramps down to `bed_db`
under the voice, back up in the tail, fades out) instead of a sidechain, so the bed depth is exact
and repeatable for breaks, news, promos and station IDs.
"""
from __future__ import annotations

import subprocess
import wave
from pathlib import Path

import numpy as np

import rj_poc as rj
from audio.loudness import normalize

SR = rj.SR
RAMP_S = 0.35
BED_UP_DB = -6.0        # bed level in pre-roll / tail, relative to the voice's loudness
FADE_OUT_S = 1.0


def channels_of(path: Path) -> int:
    p = rj.sh(["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=channels",
               "-of", "csv=p=0", path])
    return int(p.stdout.strip().splitlines()[0])


def decode(path: Path, channels: int | None = 2) -> np.ndarray:
    """Decode any file to float32 samples shaped (n, channels) at 44.1 kHz.
    channels=None keeps the file's own layout (no up/down-mix gain: needed for exact peak checks)."""
    channels = channels or channels_of(path)
    p = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", str(path), "-f", "f32le",
                        "-ac", str(channels), "-ar", str(SR), "-"], capture_output=True)
    if p.returncode != 0:
        raise RuntimeError(f"decode failed: {path}: {p.stderr.decode(errors='replace')[-300:]}")
    return np.frombuffer(p.stdout, dtype=np.float32).reshape(-1, channels)


def write_wav(path: Path, x: np.ndarray) -> Path:
    x = x if x.ndim == 2 else x[:, None]
    with wave.open(str(path), "wb") as w:
        w.setnchannels(x.shape[1]); w.setsampwidth(2); w.setframerate(SR)
        w.writeframes((np.clip(x, -1, 1) * 32767).astype(np.int16).tobytes())
    return Path(path)


def _db(x: float) -> float:
    return float(10 ** (x / 20))


def _loop_to(x: np.ndarray, n: int) -> np.ndarray:
    if len(x) == 0:
        return np.zeros((n, 2), dtype=np.float32)
    reps = int(np.ceil(n / len(x)))
    return np.tile(x, (reps, 1))[:n]


def bed_mix(voice_wav: Path, bed: Path | None, out: Path, *, bed_db: float = -18.0, pre_roll_s: float = 0.8,
            tail_s: float = 1.5, target_lufs: float = rj.FINAL_LUFS) -> float:
    """Voice over a looped bed (or over silence when bed is None). Writes stereo wav/flac, returns seconds."""
    out = Path(out)
    voice = decode(voice_wav, 1)[:, 0]
    n_pre, n_tail = int(pre_roll_s * SR), int(tail_s * SR)
    n = n_pre + len(voice) + n_tail
    vtrack = np.zeros(n, dtype=np.float32)
    vtrack[n_pre:n_pre + len(voice)] = voice
    mix = np.repeat(vtrack[:, None], 2, axis=1)
    if bed is not None:
        b = _loop_to(decode(bed, 2), n)
        # Put the bed at the voice's loudness first (RMS match is enough here; final level fixes the sum).
        v_rms = float(np.sqrt(np.mean(voice ** 2)) + 1e-9)
        b_rms = float(np.sqrt(np.mean(b ** 2)) + 1e-9)
        b = b * (v_rms / b_rms)
        up, down, ramp = _db(BED_UP_DB), _db(bed_db), int(RAMP_S * SR)
        env = np.full(n, up, dtype=np.float32)
        v0, v1 = n_pre, n_pre + len(voice)
        env[v0:v1] = down
        r0 = max(0, v0 - ramp)
        env[r0:v0] = np.linspace(up, down, v0 - r0)
        r1 = min(n, v1 + ramp)
        env[v1:r1] = np.linspace(down, up, r1 - v1)
        fade = min(n, int(FADE_OUT_S * SR))
        env[n - fade:] *= np.linspace(1, 0, fade)
        mix = mix + b * env[:, None]
    tmp = out.with_name(out.stem + "_bedmix_tmp.wav")
    write_wav(tmp, mix * 0.5)   # headroom; normalize() sets the final level
    normalize(tmp, out, target_lufs)
    tmp.unlink(missing_ok=True)
    return rj.duration_s(out)


def concat(paths: list[Path], out: Path, *, gap_s: float = 0.0, crossfade_s: float = 0.0) -> float:
    """Join files (any format) into one stereo 44.1 kHz file; gaps or crossfades between items. Returns seconds."""
    paths = [Path(p) for p in paths]
    if not paths:
        raise ValueError("concat needs at least one input")
    inputs = [a for p in paths for a in ("-i", p)]
    norm = [f"[{i}:a]aformat=sample_fmts=fltp:sample_rates={SR}:channel_layouts=stereo[a{i}]"
            for i in range(len(paths))]
    if crossfade_s > 0 and len(paths) > 1:
        steps, prev = [], "a0"
        for i in range(1, len(paths)):
            nxt = f"x{i}"
            steps.append(f"[{prev}][a{i}]acrossfade=d={crossfade_s:.3f}:c1=tri:c2=tri[{nxt}]")
            prev = nxt
        graph = ";".join(norm + steps)
        last = prev
    else:
        padded = []
        for i in range(len(paths)):
            if gap_s > 0 and i < len(paths) - 1:
                padded.append(f"[a{i}]apad=pad_dur={gap_s:.3f}[p{i}]")
            else:
                padded.append(f"[a{i}]anull[p{i}]")
        graph = ";".join(norm + padded) + ";" + "".join(f"[p{i}]" for i in range(len(paths))) + \
            f"concat=n={len(paths)}:v=0:a=1[out]"
        last = "out"
    rj.ffmpeg(*inputs, "-filter_complex", graph, "-map", f"[{last}]", "-ar", SR, *rj._codec_args(out), out)
    return rj.duration_s(out)


def pad_to(src: Path, dst: Path, seconds: float) -> float:
    """Exactly `seconds` long: pad with silence, or trim with a short fade-out. Returns seconds."""
    fade_st = max(0.0, seconds - 0.2)
    rj.ffmpeg("-i", src, "-af", f"apad=whole_dur={seconds:.3f},atrim=0:{seconds:.3f},"
              f"afade=t=out:st={fade_st:.3f}:d=0.2", "-ar", SR, *rj._codec_args(dst), dst)
    return rj.duration_s(dst)
