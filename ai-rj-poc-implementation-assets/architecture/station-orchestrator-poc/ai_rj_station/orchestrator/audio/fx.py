"""Broadcast voice chain (ENG-034): high-pass -> presence EQ -> compressor -> de-esser -> limiter -> loudness.

Same stages as rj_poc.voice_fx plus ffmpeg's `deesser`; normalisation reuses audio.loudness.normalize
(which re-checks the level after the limiter, so the result lands within +/-0.3 LU of target).
"""
from __future__ import annotations

from pathlib import Path

import rj_poc as rj
from audio.loudness import normalize

DEESSER = "deesser=i=0.4:m=0.5:f=0.5:s=o"
# TTS engines pad 0.2-0.9 s of silence at both ends; strip it (internal pauses are untouched).
TRIM_EDGES = ["silenceremove=start_periods=1:start_threshold=-50dB:start_silence=0.05", "areverse",
              "silenceremove=start_periods=1:start_threshold=-50dB:start_silence=0.08", "areverse"]


def chain_filters(*, tempo: float = 1.0, trim_s: float | None = None, deess: bool = True,
                  trim_edges: bool = True) -> list[str]:
    chain = list(TRIM_EDGES) if trim_edges else []
    if abs(tempo - 1.0) > 1e-3:
        chain.append(f"atempo={tempo:.4f}")
    chain += ["highpass=f=80", "equalizer=f=4000:t=q:w=1:g=2",
              "acompressor=threshold=-20dB:ratio=3:attack=5:release=80:makeup=2"]
    if deess:
        chain.append(DEESSER)
    if trim_s:
        chain += [f"atrim=0:{trim_s:.3f}", f"afade=t=out:st={max(0, trim_s - 0.15):.3f}:d=0.15"]
    return chain


def voice_chain(src: Path, dst: Path, *, tempo: float = 1.0, trim_s: float | None = None,
                target_lufs: float = rj.VOICE_LUFS, deess: bool = True, trim_edges: bool = True) -> dict:
    """Process a raw TTS wav into an air-ready mono 44.1 kHz voice. Returns measurements + the chain used."""
    src, dst = Path(src), Path(dst)
    chain = chain_filters(tempo=tempo, trim_s=trim_s, deess=deess, trim_edges=trim_edges)
    tmp = dst.with_name(dst.stem + "_fx_tmp.wav")
    rj.ffmpeg("-i", src, "-af", ",".join(chain), "-ar", rj.SR, "-ac", 1, "-c:a", "pcm_s16le", tmp)
    raw = rj.measure_lufs(tmp)
    out = normalize(tmp, dst, target_lufs, channels=1)
    tmp.unlink(missing_ok=True)
    return {"raw_lufs": round(raw, 1), "gain_db": round(target_lufs - raw, 1), "lufs": round(out, 1),
            "chain": chain + ["alimiter", f"loudness {target_lufs} LUFS"], "deesser": deess}
