"""Loudness measurement and normalisation (EBU R128 via ffmpeg ebur128)."""
from __future__ import annotations

import math
import re
from pathlib import Path

import rj_poc as rj

measure_lufs = rj.measure_lufs
LIMIT_LINEAR = 0.89          # ~ -1 dBFS sample peak; keeps true peak under -0.5 dBTP for typical material


def ebur128(path) -> dict:
    """Integrated loudness (LUFS), loudness range (LU) and true peak (dBTP) in one pass."""
    p = rj.sh(["ffmpeg", "-hide_banner", "-nostats", "-i", path,
               "-af", "ebur128=peak=true:framelog=quiet", "-f", "null", "-"], check=False)
    err = p.stderr
    i = re.findall(r"I:\s+(-?\d+(?:\.\d+)?)\s+LUFS", err)
    lra = re.findall(r"LRA:\s+(-?\d+(?:\.\d+)?)\s+LU", err)
    tp = re.findall(r"True peak:\s+Peak:\s+(-?(?:\d+(?:\.\d+)?|inf))\s+dBFS", err)
    f = lambda m: float(m[-1]) if m else float("nan")
    return {"lufs": f(i), "lra": f(lra), "true_peak_db": f(tp)}


def true_peak_db(path) -> float:
    return ebur128(path)["true_peak_db"]


def normalize(src: Path, dst: Path, lufs: float = rj.FINAL_LUFS, *, limit: float = LIMIT_LINEAR,
              channels: int | None = None) -> float:
    """Gain to `lufs`, brick-wall limit, write wav/flac by extension, return measured LUFS.
    One corrective pass is made when the limiter pulled the level more than 0.3 LU off target."""
    src, dst = Path(src), Path(dst)
    ch = ["-ac", channels] if channels else []
    cur = measure_lufs(src)
    gain = lufs - cur if math.isfinite(cur) else 0.0
    tmp = dst.with_name(dst.stem + "_norm_tmp.wav")
    rj.ffmpeg("-i", src, "-af", f"volume={gain:.2f}dB,alimiter=limit={limit}:level=disabled", "-ar", rj.SR, *ch,
              "-c:a", "pcm_s16le", tmp)
    got = measure_lufs(tmp)
    if math.isfinite(got) and abs(got - lufs) > 0.3:
        rj.ffmpeg("-i", tmp, "-af", f"volume={lufs - got:.2f}dB,alimiter=limit={limit}:level=disabled",
                  "-ar", rj.SR, *ch, *rj._codec_args(dst), dst)
    else:
        rj.ffmpeg("-i", tmp, "-ar", rj.SR, *ch, *rj._codec_args(dst), dst)
    tmp.unlink(missing_ok=True)
    return measure_lufs(dst)
