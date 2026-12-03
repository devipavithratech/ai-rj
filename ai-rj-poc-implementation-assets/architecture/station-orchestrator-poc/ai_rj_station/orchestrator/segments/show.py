"""Long-form show segment (ENG-077): several timed talk blocks (back-announce, topic, listener corner,
local info, sponsor, trivia, tease) written in order — each block sees what was already said — voiced,
joined with short pauses, laid over a music bed and fitted to the slot length, e.g. the 5-minute RJ
segment between songs in a talk-hour program.

Time fitting, in order: regenerate a block that overruns by > 15 % (once), speed the whole voice up by
at most 6 %, then fill the remainder with longer pauses (≤ 1.5 s each) and a longer bed tail. A segment
can therefore land within ±1 s of its target without ever cutting a sentence."""
from __future__ import annotations

import logging
from pathlib import Path

import rj_poc as rj
from segments.spoken import Voice, budget, finish

log = logging.getLogger("segments.show")
GAP_S = 0.6           # pause between blocks
MAX_GAP_S = 1.5
MAX_TEMPO = 1.06
PRE_ROLL_S = 0.8      # bed alone before the voice starts (audio.mix.bed_mix default)
MIN_TAIL_S = 1.5


def _silence(path: Path, seconds: float) -> Path:
    rj.ffmpeg("-f", "lavfi", "-i", f"anullsrc=r={rj.SR}:cl=mono", "-t", f"{max(0.01, seconds):.3f}",
              "-c:a", "pcm_s16le", path)
    return path


def _join(parts: list[Path], gaps: list[float], out: Path, work: Path) -> float:
    seq: list[Path] = []
    for i, p in enumerate(parts):
        seq.append(p)
        if i < len(gaps):
            seq.append(_silence(work / f"gap_{i}.wav", gaps[i]))
    lst = work / "join.txt"
    lst.write_text("".join(f"file '{p.resolve().as_posix()}'\n" for p in seq))
    rj.ffmpeg("-f", "concat", "-safe", "0", "-i", lst, "-ar", rj.SR, "-ac", 1, "-c:a", "pcm_s16le", out)
    return rj.duration_s(out)


def render_show(blocks, make_ctx, llm, voice: Voice, work: Path, out: Path, *, target_s: float,
                check=None, fallback=None, bed: Path | None = None) -> dict:
    """`blocks`: programs.registry.ShowBlock list. `make_ctx(block, previous_texts) -> ctx | None`
    (None skips an optional block, e.g. no approved dedication for the listener corner)."""
    work.mkdir(parents=True, exist_ok=True)
    texts, wavs, report_blocks = [], [], []
    for i, block in enumerate(blocks):
        ctx = make_ctx(block, list(texts))
        if ctx is None:
            report_blocks.append({"id": block.id, "skipped": True})
            continue
        words = budget(block.seconds, voice.wps)
        bdir = work / f"b{i}_{block.id}"
        bdir.mkdir(exist_ok=True)
        for attempt in range(2):
            script, source = rj.generate_script(llm, ctx, words, log=log.debug, check=check, fallback=fallback)
            raw, used = rj.synthesize(script["text"], voice.engine, voice.voice, bdir, cache=voice.cache,
                                      **rj.prosody_of(script))
            details = rj.tts_details(voice.engine, voice.voice)
            dur = rj.duration_s(raw)
            if dur <= block.seconds * 1.15 or attempt == 1:
                break
            words = max(6, int(rj.wc(script["text"]) * block.seconds / dur * 0.95))
            log.debug("block %s ran %.1fs for %.0fs -> asking for %d words", block.id, dur, block.seconds, words)
        fx = bdir / "fx.wav"
        rj.voice_fx(raw, fx, target_lufs=rj.VOICE_LUFS)
        texts.append(script["text"])
        wavs.append(fx)
        report_blocks.append({"id": block.id, "text": script["text"], "llm": source, "tts_engine": used,
                              "target_s": block.seconds, "seconds": round(rj.duration_s(fx), 2),
                              "used_facts": script.get("used_facts", []), **details})
    if not wavs:
        raise RuntimeError("show segment produced no blocks")

    voice_budget = target_s - PRE_ROLL_S - MIN_TAIL_S
    gaps = [GAP_S] * (len(wavs) - 1)
    joined = work / "voice_joined.wav"
    total = _join(wavs, gaps, joined, work)
    tempo = 1.0
    if total > voice_budget:
        tempo = min(MAX_TEMPO, total / voice_budget)
        sped = work / "voice_sped.wav"
        rj.voice_fx(joined, sped, tempo=tempo, target_lufs=rj.VOICE_LUFS)
        joined, total = sped, rj.duration_s(sped)
    elif gaps and total < voice_budget:
        extra = min((voice_budget - total) / len(gaps), MAX_GAP_S - GAP_S)
        if extra > 0.05:
            gaps = [GAP_S + extra] * len(gaps)
            total = _join(wavs, gaps, joined, work)
    tail = max(MIN_TAIL_S, target_s - PRE_ROLL_S - total)
    mix_report: dict = {}
    dur = finish(joined, out, work, bed=bed, tail_s=tail, report=mix_report)
    return {"kind": "show", "script": " ".join(texts), "blocks": report_blocks, "seconds": round(dur, 2),
            "target_s": target_s, "fit": {"tempo": round(tempo, 3), "gap_s": round(gaps[0], 2) if gaps else 0,
                                          "tail_s": round(tail, 2)},
            "llm": ",".join(sorted({b["llm"] for b in report_blocks if "llm" in b})),
            "tts_engine": ",".join(sorted({b["tts_engine"] for b in report_blocks if "tts_engine" in b})),
            "tts_voice": ",".join(sorted({b["tts_voice"] for b in report_blocks if b.get("tts_voice")}))[:64] or None,
            "ssml": "\n".join(b["ssml"] for b in report_blocks if b.get("ssml")) or None,
            "voice_tier": voice.tier, "ducking": mix_report or None}
