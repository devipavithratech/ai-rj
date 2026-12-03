"""Back-announce voiced over the outro of the song it names (ENG-036).

The station pushes finished files to Liquidsoap, so a voice cannot be laid over a song that is already
queued. Instead the back_announce slot schedules the song itself and renders a copy of it with the RJ
talking over its closing section — exactly how intro links are rendered over a song's start (rj_poc
render_link + duck_mix), just anchored at the other end:

    outro_start = song_len - outro_ms            (after the last vocal / full-energy moment)
    voice_start = max(outro_start + 0.5 s, song_len - voice_len - END_GAP_S)

so the voice never starts before the outro (no clash with vocals) and, when the outro is long, finishes
just before the last note. A voice longer than the outro runs on past the song's end (the music is
padded, ducking releases as the song fades). The line is 5-10 s (segments.spoken.LENGTH_RULES).

Tracks without a usable outro (outro_ms < MIN_OUTRO_MS) get the standalone back-announce between songs.
"""
from __future__ import annotations

import logging
from pathlib import Path

import numpy as np

import rj_poc as rj
from segments.spoken import LENGTH_RULES, Voice, budget, fit_length, verbatim_problems

log = logging.getLogger("segments.back_announce")

MIN_OUTRO_MS = 2500       # less closing section than this -> standalone back-announce
LEAD_S = 0.5              # voice starts at least this long after the outro begins
END_GAP_S = 1.0           # with a long outro, the voice ends this long before the song does
TAIL_S = 0.8              # music/silence after a voice that runs past the song's end


def voice_start(song_s: float, outro_ms: int, voice_s: float) -> float:
    outro_start = max(0.0, song_s - outro_ms / 1000)
    return max(outro_start + LEAD_S, song_s - voice_s - END_GAP_S)


def verify_outro(song_norm: Path, bg: Path, voice: Path, start_s: float, outro_start_s: float) -> dict:
    """Ducking under the voice (music only, where the song still plays) + placement checks."""
    orig, sr = rj.read_wav_mono(song_norm)
    ducked, _ = rj.read_wav_mono(bg)
    v, _ = rj.read_wav_mono(voice)
    active = np.where(np.abs(v) > 0.01)[0]
    v_start = start_s + (active[0] / sr if len(active) else 0)
    v_end = start_s + (active[-1] / sr if len(active) else 0)
    song_end = len(orig) / sr
    a, b = int((v_start + 0.4) * sr), int(min(v_end - 0.1, song_end - 0.1) * sr)
    depth = None
    if b - a > int(0.4 * sr):
        seg = orig[a:b]
        if rj.rms_db(seg) > -50:                       # a silent fade-out has nothing to duck
            depth = round(rj.rms_db(seg) - rj.rms_db(ducked[a:b]), 1)
    return {"voice_start_s": round(v_start, 2), "voice_end_s": round(v_end, 2), "song_end_s": round(song_end, 2),
            "outro_start_s": round(outro_start_s, 2), "voice_in_outro": bool(v_start >= outro_start_s - 0.05),
            "voice_s": round(v_end - v_start, 2), "duck_depth_db": depth}


def render_back_announce(track: rj.Track, ctx: dict, llm, voice: Voice, work: Path, out: Path, *,
                         check=None, fallback=None, verbatim: str | None = None) -> dict:
    """Copy of `track` with the back-announce (ctx prev_track = this song, next_track = what follows)
    mixed over its outro. `verbatim` re-voices a producer-edited line as written (still screened).
    Raises ValueError when the track has no usable outro."""
    if (track.outro_ms or 0) < MIN_OUTRO_MS:
        raise ValueError(f"{track.title}: outro {track.outro_ms} ms is too short to talk over")
    work.mkdir(parents=True, exist_ok=True)
    lo, hi = LENGTH_RULES["back_announce"]
    if verbatim is not None:
        script, source = {"text": verbatim, "emotion": "warm", "pace": "normal", "pauses_after_ms": [],
                          "used_facts": []}, "verbatim"
        problems = verbatim_problems(script, ctx, max(budget(hi, voice.wps), rj.wc(verbatim)), check)
        if problems:
            raise ValueError(f"verbatim text rejected: {problems}")
    else:
        script, source = rj.generate_script(llm, ctx, budget((lo + hi) / 2, voice.wps), log=log.debug,
                                            check=check, fallback=fallback)
    fit = fit_length(script, source, ctx, llm, voice, work, lo, hi, budget(hi, voice.wps), check=check,
                     fallback=fallback)
    script = fit["script"]
    vfx = work / "voice_fx.wav"
    rj.voice_fx(fit["raw"], vfx, tempo=fit["tempo"], trim_s=fit["trim_s"])
    voice_s = rj.duration_s(vfx)
    song_norm = work / "song_norm.wav"
    rj.normalize_music(track.path, song_norm)
    song_s = rj.duration_s(song_norm)
    outro_start = max(0.0, song_s - track.outro_ms / 1000)
    start = voice_start(song_s, track.outro_ms, voice_s)
    mix, bg = work / "mix_raw.wav", work / "bg_ducked.wav"
    rj.duck_mix(song_norm, vfx, mix, bg, lead_in_s=start, total_s=max(song_s, start + voice_s + TAIL_S))
    final_lufs = rj.final_level(mix, out)
    rep = verify_outro(song_norm, bg, vfx, start, outro_start)
    rep.update({"final_lufs": round(final_lufs, 1), "llm": fit["source"], "tts_engine": fit["used"],
                "script": script["text"], "used_facts": script.get("used_facts", []), "emotion": script.get("emotion"),
                "kind": "back_announce", "placement": "outro", "voice_tier": voice.tier, "seconds": rj.duration_s(out),
                "length": {"min_s": lo, "max_s": hi, "ok": lo - 0.25 <= voice_s <= hi + 0.25,
                           "voice_s": round(voice_s, 2), "steps": fit["steps"]},
                **fit["details"]})
    if fit["pad_s"] > 0.05:
        # a short line over an outro is padded by the music itself; still report it against the rule
        rep["length"]["ok"] = False
    return rep
