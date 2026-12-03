"""Audio QA for every rendered item (ENG-132): loudness, true peak, clipping, dead air, spectrum.

    analyze(path)            -> measurements
    qa_problems(path, kind=) -> [] when the file is fit to air, else human-readable problems
    bed_ducking(mix, voice)  -> voice-over-bed level difference + bed duck depth, measured on the output
    report_problems(rep)     -> ducking / length problems from a render report (links, beds, outros)
    spectrogram_png(path, png), spectral_distance(a, b) for visual checks / regression diffs

Every problem returned here is a hard check: the station regenerates a failing segment once and airs
music / a pre-recorded fallback clip instead when it fails again (AUDIO_QA_GATE, see station.py).
"""
from __future__ import annotations

import math
import re
import subprocess
from pathlib import Path

import numpy as np

import rj_poc as rj
from audio.mix import decode

SILENCE_DB = -50
SILENCE_MIN_S = 0.3
CLIP_LEVEL = 32766 / 32768          # samples at (or within 1 LSB of) full scale
# kind -> (min_s, max_s). Kinds not listed only get the generic checks.
# script_read = a program script read word for word: it is as long as the producer wrote it (up to 15 min).
# Spoken kinds with an AC length (segments.spoken.LENGTH_RULES) get that range plus 0.5 s rounding slack.
KIND_DURATION = {"station_id": (2.0, 10.0), "jingle": (2.0, 10.0), "promo": (5.0, 40.0),
                 "disclosure": (2.0, 20.0), "weather_time": (19.5, 40.5), "break": (3.0, 60.0),
                 "news": (44.5, 90.5), "dedication": (14.5, 30.5), "back_announce": (4.5, 10.5),
                 "link": (5.0, 900.0), "voice": (0.5, 120.0), "script_read": (0.5, 900.0), "program_talk": (59.5, 120.5),
                 "program_intro": (59.5, 120.5), "program_link": (5.0, 60.5), "program_outro": (19.5, 40.5)}
MIN_VOICE_OVER_BED_DB = 10.0        # voice must sit this far above the bed under it
MIN_BED_DUCK_DB = 6.0               # bed must drop at least this much when the voice starts
MIN_SONG_DUCK_DB = 2.0              # song under an intro/outro voice (sidechain) must duck at least this
MAX_RECOVERY_LOSS_DB = 3.0          # after the voice, the song must come back within this
# Kinds that are allowed long internal silences (e.g. music with a breakdown).
SILENCE_EXEMPT = {"song", "music"}


def _silences(stderr: str, total: float) -> list[tuple[float, float]]:
    runs, start = [], None
    for line in stderr.splitlines():
        m = re.search(r"silence_start:\s*(-?[\d.]+)", line)
        if m:
            start = max(0.0, float(m.group(1)))
            continue
        m = re.search(r"silence_end:\s*([\d.]+)\s*\|\s*silence_duration:\s*([\d.]+)", line)
        if m and start is not None:
            runs.append((round(start, 3), round(float(m.group(2)), 3)))
            start = None
    if start is not None:                       # silence ran to the end of the file
        runs.append((round(start, 3), round(max(0.0, total - start), 3)))
    return runs


def analyze(path: Path) -> dict:
    path = Path(path)
    x = decode(path, None)
    total = len(x) / rj.SR
    p = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-af",
                        f"silencedetect=n={SILENCE_DB}dB:d={SILENCE_MIN_S},ebur128=peak=true:framelog=quiet",
                        "-f", "null", "-"], capture_output=True, text=True)
    err = p.stderr
    i = re.findall(r"I:\s+(-?\d+(?:\.\d+)?)\s+LUFS", err)
    tp = re.findall(r"True peak:\s+Peak:\s+(-?(?:\d+(?:\.\d+)?|inf))\s+dBFS", err)
    runs = _silences(err, total)
    peak = float(np.abs(x).max()) if len(x) else 0.0
    return {
        "duration_s": round(total, 3),
        "lufs": float(i[-1]) if i else float("nan"),
        "true_peak_db": float(tp[-1]) if tp else float("nan"),
        "sample_peak_db": round(20 * math.log10(peak), 2) if peak > 0 else float("-inf"),
        "clipped_samples": int(np.count_nonzero(np.abs(x) >= CLIP_LEVEL)),
        "silence_runs": runs,
        "max_silence_s": max((d for _, d in runs), default=0.0),
    }


def qa_problems(path: Path, *, kind: str, target_lufs: float = -16.0, tol_lu: float = 1.5,
                max_true_peak: float = -0.5, max_silence_s: float = 2.0, report: dict | None = None) -> list[str]:
    """Empty list == passes. `report` (from analyze) may be passed to avoid decoding twice."""
    a = report or analyze(path)
    problems = []
    if a["duration_s"] <= 0.05:
        return ["empty or unreadable audio"]
    lo, hi = KIND_DURATION.get(kind, (0.0, math.inf))
    if not lo <= a["duration_s"] <= hi:
        problems.append(f"duration {a['duration_s']:.1f}s outside {lo:g}-{hi:g}s for {kind}")
    if not math.isfinite(a["lufs"]):
        problems.append("loudness not measurable (silent?)")
    elif abs(a["lufs"] - target_lufs) > tol_lu:
        problems.append(f"loudness {a['lufs']:.1f} LUFS, target {target_lufs:g} +/-{tol_lu:g}")
    if math.isfinite(a["true_peak_db"]) and a["true_peak_db"] > max_true_peak:
        problems.append(f"true peak {a['true_peak_db']:.1f} dBTP above {max_true_peak:g}")
    if a["clipped_samples"] > 0:
        problems.append(f"{a['clipped_samples']} clipped samples")
    if kind not in SILENCE_EXEMPT and a["max_silence_s"] > max_silence_s:
        start = max(a["silence_runs"], key=lambda r: r[1])[0]
        problems.append(f"dead air {a['max_silence_s']:.1f}s at {start:.1f}s (max {max_silence_s:g}s)")
    return problems


def _lag(m: np.ndarray, v: np.ndarray, n0: int, max_lag_s: float = 0.05, win_s: float = 3.0) -> int:
    """Samples by which the voice sits later than n0 in the mix (FFT cross-correlation, +/- max_lag_s)."""
    lag, n = int(max_lag_s * rj.SR), min(len(v), int(win_s * rj.SR))
    lo = max(0, n0 - lag)
    seg = m[lo:n0 + n + lag]
    if n < rj.SR // 10 or len(seg) < n:
        return 0
    size = len(seg) + n
    c = np.fft.irfft(np.fft.rfft(seg, size) * np.conj(np.fft.rfft(v[:n], size)), size)[: len(seg) - n + 1]
    return int(np.argmax(c)) + lo - n0


def bed_ducking(mix: Path, voice: Path, *, pre_roll_s: float = 0.8, ramp_s: float = 0.35) -> dict:
    """Ducking correctness for a voice-over-bed segment, measured on the rendered output: the voice
    (known, placed at pre_roll_s) is projected out of the mix by least squares, the residual under the
    voice is the bed. Returns voice_over_bed_db (voice level minus bed level under it) and bed_duck_db
    (bed level in the pre-roll minus bed level under the voice)."""
    m = decode(mix, 1)[:, 0].astype(np.float64)
    v = decode(voice, 1)[:, 0].astype(np.float64)
    n0 = int(pre_roll_s * rj.SR)
    n0 += _lag(m, v, n0)                    # the output limiter delays the signal by a few ms
    v = v[: max(0, len(m) - n0)]
    seg = m[n0:n0 + len(v)]
    edge = int(ramp_s * rj.SR)
    inner = slice(edge, max(edge, len(v) - edge))
    vv, ss = v[inner], seg[inner]
    db = lambda x: 20 * math.log10(math.sqrt(float(np.mean(x ** 2))) + 1e-9)
    if len(vv) < rj.SR // 2 or n0 - edge < rj.SR // 10:
        return {}
    g = float(np.dot(ss, vv) / (np.dot(vv, vv) + 1e-12))
    bed_under = ss - g * vv
    bed_up = m[: n0 - edge]
    return {"voice_over_bed_db": round(db(g * vv) - db(bed_under), 1),
            "bed_duck_db": round(db(bed_up) - db(bed_under), 1)}


def report_problems(rep: dict | None) -> list[str]:
    """Hard problems from a render report: ducking of intro/outro links and bed mixes, AC length."""
    rep = rep or {}
    problems = []
    duck = rep.get("ducking") or {}
    vob, bd = duck.get("voice_over_bed_db"), duck.get("bed_duck_db")
    if vob is not None and vob < MIN_VOICE_OVER_BED_DB:
        problems.append(f"voice only {vob:.1f} dB above the bed (min {MIN_VOICE_OVER_BED_DB:g})")
    if bd is not None and bd < MIN_BED_DUCK_DB:
        problems.append(f"bed ducks only {bd:.1f} dB under the voice (min {MIN_BED_DUCK_DB:g})")
    depth = rep.get("duck_depth_db")
    if depth is not None and math.isfinite(depth) and depth < MIN_SONG_DUCK_DB:
        problems.append(f"song ducks only {depth:.1f} dB under the voice (min {MIN_SONG_DUCK_DB:g})")
    rec = rep.get("music_recovery_delta_db")
    if rec is not None and math.isfinite(rec) and rec < -MAX_RECOVERY_LOSS_DB:
        problems.append(f"song does not recover after the voice ({rec:.1f} dB)")
    if rep.get("voice_ends_before_vocals") is False:
        problems.append("voice runs into the vocals")
    if rep.get("voice_in_outro") is False:
        problems.append("back-announce starts before the outro")
    length = rep.get("length") or {}
    if length.get("ok") is False:
        problems.append(f"length outside {length.get('min_s'):g}-{length.get('max_s'):g}s")
    return problems


def spectrum_db(path: Path, bands: int = 48) -> np.ndarray:
    """Average magnitude spectrum in log-spaced bands (dB), for coarse regression diffs."""
    x = decode(path, 1)[:, 0]
    n = 4096
    if len(x) < n:
        x = np.pad(x, (0, n - len(x)))
    frames = np.lib.stride_tricks.sliding_window_view(x, n)[:: n // 2]
    mag = np.abs(np.fft.rfft(frames * np.hanning(n), axis=1)).mean(axis=0)
    freqs = np.fft.rfftfreq(n, 1 / rj.SR)
    edges = np.geomspace(40, rj.SR / 2, bands + 1)
    out = [mag[(freqs >= a) & (freqs < b)].mean() if np.any((freqs >= a) & (freqs < b)) else 1e-9
           for a, b in zip(edges[:-1], edges[1:])]
    db = 20 * np.log10(np.asarray(out) + 1e-9)
    return db - db.max()


def spectral_distance(a: Path, b: Path) -> float:
    """Mean absolute difference (dB) between two files' normalised band spectra. 0 = same tonal balance."""
    return float(np.mean(np.abs(spectrum_db(a) - spectrum_db(b))))


def spectrogram_png(path: Path, out_png: Path) -> bool:
    """matplotlib spectrogram if available, else ffmpeg showspectrumpic. True when a PNG was written."""
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        x = decode(path, 1)[:, 0]
        fig, ax = plt.subplots(figsize=(10, 3.5))
        ax.specgram(x, NFFT=2048, Fs=rj.SR, noverlap=1024, cmap="magma")
        ax.set_xlabel("seconds"); ax.set_ylabel("Hz"); ax.set_ylim(0, 16000)
        ax.set_title(Path(path).name)
        fig.tight_layout(); fig.savefig(out_png, dpi=100); plt.close(fig)
        return Path(out_png).exists()
    except ImportError:
        pass
    try:
        rj.ffmpeg("-i", path, "-lavfi", "showspectrumpic=s=1024x384:legend=1", out_png)
        return Path(out_png).exists()
    except Exception:
        return False
