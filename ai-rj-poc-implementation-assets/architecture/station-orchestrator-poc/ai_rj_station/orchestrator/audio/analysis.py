"""Track analysis for ingest (ENG-021): duration, loudness, BPM, energy, intro/outro detection.

Audio is decoded to mono float32 with ffmpeg (falls back to soundfile / the wave module), so any
format ffmpeg reads works. BPM comes from an onset-envelope autocorrelation in numpy, with librosa
(if importable) as an alternative/fallback backend. Intro = time until the short-term energy rises to near the body level of
the song (the part an RJ can talk over); outro = length of the closing section after the last
full-energy moment.
"""
from __future__ import annotations

import logging
import re
import shutil
import subprocess
import wave
from pathlib import Path

import numpy as np

log = logging.getLogger("audio.analysis")

SR = 22050
HOP_S = 0.02                 # envelope resolution (20 ms)
WIN_S = 0.05                 # RMS window
RISE_DB = 4.0                # "near body level" = within this many dB of the body loudness
MIN_CONTRAST_DB = 3.0        # intro must be at least this much quieter than the body to count
HOLD_S = 2.0                 # energy must stay up this long (rejects a single loud hit in the intro)


# --------------------------------------------------------------------------- #
# Decoding
# --------------------------------------------------------------------------- #

def load_mono(path, sr: int = SR) -> tuple[np.ndarray, int]:
    """Decode any audio file to mono float32 in [-1, 1]."""
    path = Path(path)
    if shutil.which("ffmpeg"):
        p = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", str(path),
                            "-ac", "1", "-ar", str(sr), "-f", "f32le", "-"], capture_output=True)
        if p.returncode == 0 and p.stdout:
            return np.frombuffer(p.stdout, dtype=np.float32).copy(), sr
        log.warning("ffmpeg could not decode %s: %s", path.name, p.stderr.decode(errors="replace")[-200:])
    try:
        import soundfile as sf
        data, file_sr = sf.read(str(path), dtype="float32", always_2d=True)
        return _resample(data.mean(axis=1), file_sr, sr), sr
    except ImportError:
        pass
    with wave.open(str(path)) as w:      # last resort: 16-bit PCM wav
        ch, file_sr = w.getnchannels(), w.getframerate()
        data = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768
    return _resample(data.reshape(-1, ch).mean(axis=1), file_sr, sr), sr


def _resample(x: np.ndarray, src: int, dst: int) -> np.ndarray:
    if src == dst or len(x) == 0:
        return x.astype(np.float32)
    n = int(round(len(x) * dst / src))
    return np.interp(np.linspace(0, len(x) - 1, n), np.arange(len(x)), x).astype(np.float32)


def measure_lufs(path) -> float | None:
    """Integrated loudness via ffmpeg ebur128; None when ffmpeg is unavailable or fails."""
    if not shutil.which("ffmpeg"):
        return None
    p = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(path),
                        "-af", "ebur128=framelog=quiet", "-f", "null", "-"], capture_output=True, text=True)
    m = re.findall(r"I:\s+(-?\d+(?:\.\d+)?)\s+LUFS", p.stderr)
    return float(m[-1]) if m else None


# --------------------------------------------------------------------------- #
# Features
# --------------------------------------------------------------------------- #

def rms_envelope_db(x: np.ndarray, sr: int, hop_s: float = HOP_S, win_s: float = WIN_S) -> np.ndarray:
    hop, win = max(1, int(hop_s * sr)), max(1, int(win_s * sr))
    if len(x) < win:
        return np.array([20 * np.log10(np.sqrt(np.mean(x ** 2)) + 1e-9)]) if len(x) else np.array([-120.0])
    n = 1 + (len(x) - win) // hop
    csum = np.concatenate([[0.0], np.cumsum(x.astype(np.float64) ** 2)])
    starts = np.arange(n) * hop
    ms = (csum[starts + win] - csum[starts]) / win
    return 10 * np.log10(ms + 1e-12)


def _smooth(env: np.ndarray, frames: int) -> np.ndarray:
    """Moving average in the power domain (so loud hits count properly), returned in dB."""
    if frames <= 1 or len(env) < frames:
        return env
    p = 10 ** (env / 10)
    k = np.ones(frames) / frames
    return 10 * np.log10(np.convolve(p, k, mode="same") + 1e-12)


def onset_envelope(x: np.ndarray, sr: int, hop_s: float = 0.01) -> tuple[np.ndarray, float]:
    """Spectral-flux onset strength (positive log-magnitude differences), frame rate = 1/hop_s."""
    hop, n_fft = int(hop_s * sr), 1024
    if len(x) < n_fft + hop:
        return np.zeros(1), 1 / hop_s
    n = 1 + (len(x) - n_fft) // hop
    idx = np.arange(n_fft)[None, :] + hop * np.arange(n)[:, None]
    frames = x[idx] * np.hanning(n_fft)[None, :]
    mag = np.log1p(100 * np.abs(np.fft.rfft(frames, axis=1)))
    flux = np.maximum(0, np.diff(mag, axis=0)).sum(axis=1)
    flux = np.concatenate([[0.0], flux])
    return flux - flux.mean(), 1 / hop_s


def estimate_bpm(x: np.ndarray, sr: int, lo: float = 60, hi: float = 180) -> float | None:
    """Tempo by onset-envelope autocorrelation, with a mild preference for 90-140 BPM."""
    env, fps = onset_envelope(x, sr)
    if len(env) < fps * 4:
        return None
    env = env[: int(fps * 120)]                      # two minutes is plenty
    ac = np.correlate(env, env, mode="full")[len(env) - 1:]
    lags = np.arange(int(fps * 60 / hi), int(fps * 60 / lo) + 1)
    if ac[0] <= 0 or lags[-1] >= len(ac):
        return None
    bpms = 60 * fps / lags
    prior = np.exp(-0.5 * (np.log2(bpms / 115) / 0.5) ** 2)
    score = ac[lags] / ac[0] * prior
    i = int(np.argmax(score))
    if score[i] <= 0:
        return None
    # parabolic refinement of the peak lag
    if 0 < i < len(lags) - 1:
        a, b, c = ac[lags[i - 1]], ac[lags[i]], ac[lags[i + 1]]
        d = (a - c) / (2 * (a - 2 * b + c)) if (a - 2 * b + c) != 0 else 0.0
        return round(float(60 * fps / (lags[i] + d)), 1)
    return round(float(bpms[i]), 1)


def _librosa_bpm(x: np.ndarray, sr: int) -> float | None:
    try:
        import librosa
    except ImportError:
        return None
    try:
        tempo, _ = librosa.beat.beat_track(y=x, sr=sr)
        val = float(np.atleast_1d(tempo)[0])
        return round(val, 1) if val > 0 else None
    except Exception as e:  # librosa/numba version trouble should never break ingest
        log.debug("librosa beat_track failed: %s", e)
        return None


def detect_intro_outro(env_db: np.ndarray, hop_s: float = HOP_S) -> tuple[int, int, float]:
    """Return (intro_ms, outro_ms, body_db) from a short-term RMS envelope in dB."""
    if len(env_db) < int(4 / hop_s):
        return 0, 0, float(np.max(env_db) if len(env_db) else -120.0)
    sm = _smooth(env_db, int(0.5 / hop_s))          # half-second loudness
    audible_idx = np.nonzero(sm > sm.max() - 40)[0]
    body = float(np.percentile(sm[audible_idx], 75))  # typical loudness of the full song
    first = int(audible_idx[0])                      # skip leading digital silence
    head_db = float(np.median(sm[first:first + int(2 / hop_s)]))
    hold = int(HOLD_S / hop_s)
    intro_ms = 0
    if body - head_db >= MIN_CONTRAST_DB:
        thresh = (head_db + body) / 2                # halfway between intro level and body level (dB)
        above = sm >= thresh
        run = np.convolve(above.astype(float), np.ones(hold), mode="full")[hold - 1:]  # sum(above[i:i+hold])
        ok = np.nonzero(run >= 0.9 * hold)[0]
        if len(ok) and ok[0] > first:
            start = int(ok[0])
            # refine to the onset: steepest rise of the raw envelope around the smoothed crossing
            lo, hi = max(0, start - int(0.4 / hop_s)), min(len(env_db) - 1, start + int(0.4 / hop_s))
            rise = np.diff(env_db[lo:hi + 1])
            onset = lo + int(np.argmax(rise)) + 1 if len(rise) else start
            # the window that first contains the hit starts ~(win - hop/2) before it
            intro_ms = int(round((onset * hop_s + WIN_S - hop_s / 2) * 1000))
    # outro: the closing section after the last full-energy moment
    ok_end = np.nonzero(sm >= body - RISE_DB)[0]
    last = int(ok_end[-1]) if len(ok_end) else len(sm) - 1
    outro_ms = int(round((len(sm) - 1 - last) * hop_s * 1000))
    return intro_ms, outro_ms, body


def energy_score(body_db: float, onset_rate: float, bpm: float | None) -> float:
    """Heuristic 0..1 'energy': loudness of the body, onset density and tempo."""
    loud = np.clip((body_db + 35) / 25, 0, 1)              # -35 dBFS -> 0, -10 dBFS -> 1
    dens = np.clip(onset_rate / 6, 0, 1)                   # onsets per second
    tempo = np.clip(((bpm or 110) - 60) / 120, 0, 1)
    return round(float(0.45 * loud + 0.35 * dens + 0.20 * tempo), 3)


def _onset_rate(x: np.ndarray, sr: int) -> float:
    env, fps = onset_envelope(x, sr)
    if len(env) < 3:
        return 0.0
    thr = env.mean() + 1.5 * env.std()
    peaks = (env[1:-1] > thr) & (env[1:-1] >= env[:-2]) & (env[1:-1] > env[2:])
    return float(peaks.sum()) / (len(env) / fps)


def analyze_track(path, *, bpm_backend: str = "auto", lufs: bool = True) -> dict:
    """Analyse one audio file -> dict(duration_s, lufs, bpm, energy, intro_ms, outro_ms).

    bpm_backend: "numpy" (onset autocorrelation), "librosa" (beat_track), or "auto" = numpy, then
    librosa if numpy finds no tempo. On the demo library numpy was within 0.5 BPM, librosa within 2.5.
    """
    x, sr = load_mono(path)
    duration = round(len(x) / sr, 3)
    if len(x) == 0:
        return {"duration_s": 0.0, "lufs": None, "bpm": None, "energy": None, "intro_ms": 0, "outro_ms": 0}
    env = rms_envelope_db(x, sr)
    intro_ms, outro_ms, body_db = detect_intro_outro(env)
    if bpm_backend == "librosa":
        bpm = _librosa_bpm(x, sr) or estimate_bpm(x, sr)
    else:
        bpm = estimate_bpm(x, sr) or (_librosa_bpm(x, sr) if bpm_backend == "auto" else None)
    return {
        "duration_s": duration,
        "lufs": measure_lufs(path) if lufs else None,
        "bpm": bpm,
        "energy": energy_score(body_db, _onset_rate(x, sr), bpm),
        "intro_ms": intro_ms,
        "outro_ms": outro_ms,
    }
