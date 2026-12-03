"""Voice segments that play on their own (not over a song intro): time/weather, back-announce, news,
trivia, dedication, station ID, promo, disclosure, urgent announcements (ENG-036/037/055/056/057/072).

Pipeline: word budget from target seconds -> script (LLM + guardrails, or verbatim text) -> TTS in the
program's voice -> voice FX -> optional music bed / stinger -> loudness to the station target.

Length rule (ENG-036/037/055/056/072). Kinds in LENGTH_RULES must air within [min, max] seconds, measured on
the finished file (the voice-over-outro back-announce measures the voice itself). In order:
  1. budget: the word budget aims at the middle of the range, minus the file's fixed padding;
  2. after TTS, a line that is too long is regenerated shorter (twice), then sped up by <= 12 %, then
     trailing sentences are dropped (never a cut mid-word);
  3. a line that is too short is regenerated once asking for more words (real LLMs only), then extended
     with sentences built ONLY from the context (allowed facts, time, weather numbers, station name,
     headlines recap, next song) that still pass the guardrails;
  4. whatever is still missing is padded with a music bed (longer bed tail) — or up to 1 s of silence
     when no bed exists. A segment that cannot be brought into range keeps `length_ok: False`; audio QA
     (KIND_DURATION) then rejects it and the station airs music instead.
"""
from __future__ import annotations

import logging
import os
import math
import re
import shutil
from dataclasses import dataclass
from pathlib import Path

import rj_poc as rj
from tts.prosody import has_tags, strip_tags

log = logging.getLogger("segments")

# kind -> (min_s, max_s) of the finished item (AC of ENG-036 / ENG-037 / ENG-055 / ENG-056 / ENG-072).
# station_id: the voiced ID is a stinger + a short line; the whole item must stay a 3-8 s ID (ENG-037),
# so the stinger's length comes out of the line's word budget.
LENGTH_RULES = {"back_announce": (5.0, 10.0), "weather_time": (20.0, 40.0), "dedication": (15.0, 30.0),
                "news": (45.0, 90.0), "station_id": (3.0, 8.0),
                "program_talk": (60.0, 120.0),           # select flow: the AI RJ talks 1-2 minutes
                "program_intro": (60.0, 120.0),          # mirror flow: program start
                "program_link": (max(8.0, float(os.environ.get("LINK_SECONDS", "20")) - 5),
                                 float(os.environ.get("LINK_SECONDS", "20")) + 10),   # between songs
                "program_outro": (20.0, 40.0)}
LENGTH_TOL_S = 0.25           # rounding slack when checking the finished file
MAX_TEMPO = 1.12
MIN_TEMPO = 0.94              # a slightly slower read is fine; slower sounds drugged
RECAP = "@recap:"
SILENCE_PAD_MAX_S = 1.0       # without a bed, never pad more than this (QA flags dead air at 2 s)
PLAIN_OVERHEAD_S = 0.8        # _stereo_pad: 0.3 s lead + 0.5 s tail
BED_PRE_ROLL_S = 0.8          # audio.mix.bed_mix default pre-roll
BED_TAIL_S = 1.5
MIN_VOICE_S = 1.5             # a stinger that leaves less than this for the voice is dropped


@dataclass
class Voice:
    """How to speak: `engine` is a mode string (auto|edge|espeak) or a tts.router.TTSRouter, `voice` the
    edge voice name or a tts.base.VoiceProfile; `wps` the measured words per second for budgets;
    `cache` an optional tts.cache.TTSCache; `tier` the voice tier the profile came from (ENG-105)."""
    engine: object = "auto"
    voice: object = "en-IN-NeerjaNeural"
    wps: float = rj.WORDS_PER_SEC
    cache: object = None
    tier: str | None = None


def budget(seconds: float, wps: float) -> int:
    return max(6, int(seconds * wps))


def verbatim_problems(script: dict, ctx: dict, max_words: int, check=None) -> list[str]:
    """What blocks a verbatim read (sponsor / house promo / disclosure / urgent announcement / a
    producer-edited line): it airs exactly as written, so only the safety checks count (blocklist,
    moderation, markup, required mentions). Not applied: invented numbers / unknown entities (the text
    IS the source) and anti-repetition (ENG-030 targets generated RJ talk; a sponsor read or the
    disclosure repeats word for word by design, similarity 1.0 must not skip it)."""
    try:
        from guardrails.repetition import is_repetition_problem
    except ImportError:                                   # basic rj_poc checks have no repetition guard
        def is_repetition_problem(p):
            return False
    problems = (check or rj.check_script)(script, ctx, max_words)
    return [p for p in problems if "numbers" not in p and "entities" not in p and not is_repetition_problem(p)]


def _stereo_pad(src: Path, dst: Path, lead_ms: int = 300, tail_s: float = 0.5) -> None:
    rj.ffmpeg("-i", src, "-af", f"adelay={lead_ms}:all=1,apad=pad_dur={tail_s},pan=stereo|c0=c0|c1=c0",
              "-ar", rj.SR, "-c:a", "pcm_s16le", dst)


def finish(voice_wav: Path, out: Path, work: Path, *, bed: Path | None = None, stinger: Path | None = None,
           tail_s: float = BED_TAIL_S, silence_tail_s: float = 0.5, report: dict | None = None) -> float:
    """Voice -> (bed) -> (stinger first) -> station loudness. Returns final duration. With a bed, `report`
    receives the bed-mix ducking measurements (audio.qa.bed_ducking)."""
    body = work / "body.wav"
    if bed is not None and Path(bed).exists():
        from audio.mix import bed_mix
        bed_mix(voice_wav, Path(bed), body, tail_s=tail_s)
        if report is not None:
            try:
                from audio.qa import bed_ducking
                report.update(bed_ducking(body, voice_wav, pre_roll_s=BED_PRE_ROLL_S))
            except Exception as e:                     # measurement only; never blocks a render
                log.debug("bed ducking measurement failed: %s", e)
    else:
        _stereo_pad(voice_wav, body, tail_s=silence_tail_s)
    if stinger is not None and Path(stinger).exists():
        from audio.mix import concat
        joined = work / "joined.wav"
        concat([Path(stinger), body], joined)
        body = joined
    rj.final_level(body, out)
    return rj.duration_s(out)


# --------------------------------------------------------------------------- #
# Length fitting
# --------------------------------------------------------------------------- #

def _sentences(text: str) -> list[str]:
    return [s for s in re.split(r"(?<=[.!?])\s+", text.strip()) if s]


def _song(t: dict) -> str:
    return f"{t['title']} by {t['artist']}" if t.get("artist") else t["title"]


def extension_lines(ctx: dict) -> list[tuple[str, str | None]]:
    """Extra sentences a too-short line may borrow, built only from CONTEXT: (sentence, used_fact).
    Lines starting with RECAP repeat what was said on purpose (the news recap) and skip the dedup."""
    kind = ctx.get("kind")
    if str(ctx.get("language_style") or "").lower() in ("tamil", "tanglish"):
        return _tamil_extension_lines(ctx)
    out: list[tuple[str, str | None]] = []
    wi = ctx.get("weather_info") or {}
    if kind == "weather_time":
        if wi.get("rain_chance") is not None:
            out.append((f"The chance of rain is {wi['rain_chance']} percent.", None))
        if ctx.get("weather"):
            out.append((f"Right now it's {ctx['weather']}.", None))
    if kind == "news" and ctx.get("news"):
        out.append((RECAP + "Once more, the headlines.", None))
        out += [(RECAP + f"From {n['source']}: {n['headline'].rstrip('.')}.", None) for n in ctx["news"]]
        out.append(("That's the news for now.", None))
    if ctx.get("dedication"):
        out.append((f"This one is for you, {ctx['dedication']['name']}.", None))
    prev, nxt = ctx.get("prev_track"), ctx.get("next_track")
    if prev:
        out.append((f"That was {_song(prev)}.", None))
    for t in (prev, nxt):
        out += [(f, f) for f in (t or {}).get("facts") or []]
    if nxt and kind != "news":
        out.append((f"Coming up next, {_song(nxt)}.", None))
    if ctx.get("local_time") and kind not in ("back_announce",):
        out.append((f"The time is {ctx['local_time']}.", None))
    station = (ctx.get("station") or {}).get("name")
    if station:
        out.append((f"You're listening to {station}.", None))
    out += [("Thanks for spending some time with us.", None), ("Stay with us.", None)]
    return out


def _tamil_extension_lines(ctx: dict) -> list[tuple[str, str | None]]:
    """AIRJ-132: padding for a Tamil / Tanglish program talk, in spoken Tamil (the Tamil voice must not switch
    to English mid-talk). Song facts are English text, so they are not used here. The time stays as digits:
    the Tamil normaliser says it in Tamil before TTS."""
    out: list[tuple[str, str | None]] = []
    prev, nxt = ctx.get("prev_track"), ctx.get("next_track")
    if ctx.get("dedication"):
        out.append((f"இந்த பாட்டு உங்களுக்காக, {ctx['dedication']['name']}.", None))
    if prev:
        out.append((f"இப்போ கேட்டது {prev['title']}.", None))
    if nxt and ctx.get("kind") != "news":
        out.append((f"அடுத்து வர்றது {nxt['title']}.", None))
    if ctx.get("local_time") and ctx.get("kind") != "back_announce":
        out.append((f"இப்போ நேரம் {ctx['local_time']}.", None))
    station = (ctx.get("station") or {}).get("name")
    if station:
        out.append((f"நீங்க கேட்டுக்கிட்டு இருக்கிறது {station}.", None))
    out += [("எங்க கூட நேரம் செலவிடுறதுக்கு ரொம்ப நன்றி.", None), ("எங்க கூடவே இருங்க.", None)]
    return out


def _said(line: str, text_lower: str) -> bool:
    """True when the line adds nothing new: most of its content words / numbers are already in the text."""
    if line.lower().rstrip(".") in text_lower:
        return True
    words = [w for w in re.findall(r"[\w']+", line.lower()) if len(w) > 3 or w.isdigit()]
    have = set(re.findall(r"[\w']+", text_lower))
    return bool(words) and sum(w in have for w in words) / len(words) >= 0.6


def extend_script(script: dict, ctx: dict, need_words: int, max_words: int, check=None) -> dict | None:
    """Append context-only sentences until `need_words` more words are said; each addition must keep the
    script passing the guardrails. None when nothing could be added."""
    check = check or rj.check_script
    text, used, added = script["text"].rstrip(), list(script.get("used_facts") or []), 0
    lowered = text.lower()
    for line, fact in extension_lines(ctx):
        if added >= need_words:
            break
        if line.startswith(RECAP):
            line = line[len(RECAP):]
        elif _said(line, lowered):
            continue
        cand = {**script, "text": f"{text} {line}", "used_facts": used + ([fact] if fact else [])}
        try:
            problems = check(cand, ctx, max(max_words, rj.wc(cand["text"])))
        except Exception:
            problems = ["check failed"]
        if problems:
            continue
        text, used, added, lowered = cand["text"], cand["used_facts"], added + rj.wc(line), cand["text"].lower()
    if not added:
        return None
    return {**script, "text": text, "used_facts": used, "pauses_after_ms": []}


def _longer(llm, ctx, max_words: int, min_words: int, check) -> dict | None:
    """One extra LLM call asking for a longer line; kept only if it passes the guardrails and is longer."""
    check = check or rj.check_script
    try:
        cand = llm.generate(ctx, max_words, f"Your line was too short for the slot: use between {min_words} and "
                                            f"{max_words} words, adding only facts from CONTEXT.")
        if not check(cand, ctx, max_words) and rj.wc(cand.get("text", "")) >= min_words * 0.8:
            return cand
    except Exception as e:
        log.debug("longer-line request failed: %s", e)
    return None


def fit_length(script: dict, source: str, ctx: dict, llm, voice: Voice, work: Path, lo_v: float, hi_v: float,
               max_words: int, *, check=None, fallback=None) -> dict:
    """Bring the spoken voice into [lo_v, hi_v] seconds (see the module docstring for the order).
    Returns {raw, script, source, used, tempo, trim_s, pad_s, voice_s, details, steps}."""
    steps: list[str] = []
    real_llm = not str(source).startswith(("template", "verbatim")) and getattr(llm, "name", "") != "template"

    def synth(sc):
        raw, used = rj.synthesize(sc["text"], voice.engine, voice.voice, work, cache=voice.cache, **rj.prosody_of(sc))
        return raw, used, rj.duration_s(raw), rj.tts_details(voice.engine, voice.voice)

    raw, used, vd, details = synth(script)
    for _ in range(2):
        if vd > hi_v and source != "verbatim":
            words = max(6, int(rj.wc(script["text"]) * hi_v / vd * 0.92))
            steps.append(f"long {vd:.1f}s -> regenerate {words} words")
            script, source = rj.generate_script(llm, ctx, words, log=log.debug, check=check, fallback=fallback)
        elif vd < lo_v and real_llm:
            cand = _longer(llm, ctx, max_words, budget(lo_v, voice.wps), check)
            steps.append(f"short {vd:.1f}s -> ask for a longer line ({'ok' if cand else 'no'})")
            if cand is None:
                break
            script, real_llm = cand, False          # only one extra call for length
        else:
            break
        raw, used, vd, details = synth(script)
    if vd < lo_v and source != "verbatim":
        need = math.ceil((lo_v - vd) * voice.wps) + 1
        ext = extend_script(script, ctx, need, max(max_words, rj.wc(script["text"]) + need + 8), check)
        if ext is not None:
            steps.append(f"short {vd:.1f}s -> extended with context lines")
            script = ext
            raw, used, vd, details = synth(script)
    tempo, trim_s = 1.0, None
    if vd > hi_v:
        sents = _sentences(script["text"])
        while len(sents) > 1 and vd > hi_v * MAX_TEMPO:
            sents = sents[:-1]
            cand = {**script, "text": " ".join(sents), "pauses_after_ms": []}
            if (check or rj.check_script)(cand, ctx, max_words):
                break                               # the shorter line would drop something required
            script = cand
            steps.append("long -> dropped the last sentence")
            raw, used, vd, details = synth(script)
        if vd > hi_v:
            tempo = min(MAX_TEMPO, vd / hi_v * 1.01)
            if vd / tempo > hi_v:
                trim_s = hi_v
            steps.append(f"long {vd:.1f}s -> tempo x{tempo:.2f}{' + trim' if trim_s else ''}")
    elif vd < lo_v and vd / MIN_TEMPO >= lo_v:
        tempo = max(MIN_TEMPO, vd / lo_v * 0.99)
        steps.append(f"short {vd:.1f}s -> tempo x{tempo:.2f}")
    voice_s = min(vd / tempo, trim_s or math.inf)
    pad_s = max(0.0, lo_v - voice_s)
    return {"raw": raw, "script": script, "source": source, "used": used, "tempo": tempo, "trim_s": trim_s,
            "pad_s": pad_s, "voice_s": voice_s, "details": details, "steps": steps}


# --------------------------------------------------------------------------- #
# Renderer
# --------------------------------------------------------------------------- #

def render_spoken(ctx: dict, llm, voice: Voice, work: Path, out: Path, *, seconds: float = 20.0,
                  max_words: int | None = None, verbatim: str | None = None, check=None, fallback=None,
                  bed: Path | None = None, stinger: Path | None = None, length: tuple[float, float] | None = None,
                  pad_bed: Path | None = None) -> dict:
    """`length` = (min_s, max_s) of the finished file (LENGTH_RULES); `pad_bed` is the bed used to pad a
    short segment that has no bed of its own."""
    work.mkdir(parents=True, exist_ok=True)
    stinger = stinger if stinger is not None and Path(stinger).exists() else None
    bed = bed if bed is not None and Path(bed).exists() else None
    sting_s = rj.duration_s(stinger) if stinger else 0.0
    overhead = sting_s + (BED_PRE_ROLL_S + BED_TAIL_S if bed else PLAIN_OVERHEAD_S)
    if length and stinger and length[1] - overhead < MIN_VOICE_S:
        log.warning("stinger %s (%.1fs) leaves no room for the voice in %g-%gs -> voice only",
                    Path(stinger).name, sting_s, *length)
        stinger, sting_s = None, 0.0
        overhead = BED_PRE_ROLL_S + BED_TAIL_S if bed else PLAIN_OVERHEAD_S
    if length:
        lo, hi = length
        seconds = (lo + hi) / 2
        max_words = max_words or budget(hi - overhead, voice.wps)
        target_words = budget(seconds - overhead, voice.wps)
    else:
        max_words = max_words or budget(seconds, voice.wps)
        target_words = max_words
    if verbatim is not None:
        # paid reads / urgent text / program scripts are aired exactly as written, but still pass the safety
        # checks. The program's emotion (ctx["emotion"]) is the default; inline [tags] change it per line.
        script = {"text": verbatim, "emotion": ctx.get("emotion") or "warm", "pace": "normal",
                  "pauses_after_ms": [], "used_facts": []}
        words = strip_tags(verbatim)                     # what is heard: checks never see the [tags]
        problems = verbatim_problems({**script, "text": words}, {**ctx, "must_mention": []},
                                     max(max_words, rj.wc(words)), check)
        if problems:
            raise ValueError(f"verbatim text rejected: {problems}")
        source = "verbatim"
    else:
        script, source = rj.generate_script(llm, ctx, target_words, log=log.debug, check=check, fallback=fallback)
    fit: dict = {}
    if length:
        fit = fit_length(script, source, ctx, llm, voice, work, lo - overhead, hi - overhead, max_words,
                         check=check, fallback=fallback)
        script, source, raw, used = fit["script"], fit["source"], fit["raw"], fit["used"]
        details = fit["details"]
    else:
        raw, used = rj.synthesize(script["text"], voice.engine, voice.voice, work, cache=voice.cache,
                                  **rj.prosody_of(script))
        details = rj.tts_details(voice.engine, voice.voice)
    voiced = work / "voice_fx.wav"
    rj.voice_fx(raw, voiced, tempo=fit.get("tempo", 1.0), trim_s=fit.get("trim_s"), target_lufs=rj.VOICE_LUFS)
    tail, silence_tail, pad = BED_TAIL_S, 0.5, fit.get("pad_s", 0.0)
    if pad > 0.05:
        if bed is None and pad_bed is not None and Path(pad_bed).exists():
            bed = Path(pad_bed)                          # switching to a bed adds its pre-roll + tail
            pad = max(0.0, pad - (BED_PRE_ROLL_S + BED_TAIL_S - PLAIN_OVERHEAD_S))
        if bed is not None:
            tail = BED_TAIL_S + pad
        else:
            silence_tail = 0.5 + min(pad, SILENCE_PAD_MAX_S)
    mix_report: dict = {}
    dur = finish(voiced, out, work, bed=bed, stinger=stinger, tail_s=tail, silence_tail_s=silence_tail,
                 report=mix_report)
    rep = {"script": strip_tags(script["text"]), "llm": source, "tts_engine": used, "seconds": round(dur, 2),
           "used_facts": script.get("used_facts", []), "emotion": script.get("emotion"), "kind": ctx.get("kind"),
           "voice_tier": voice.tier, **details}
    if mix_report:
        rep["ducking"] = mix_report
    if has_tags(script["text"]):
        rep["script_markup"] = script["text"]             # as written, with its [emotion] / [pause] tags
    if length:
        rep["length"] = {"min_s": lo, "max_s": hi, "ok": lo - LENGTH_TOL_S <= dur <= hi + LENGTH_TOL_S,
                         "steps": fit["steps"], "tempo": round(fit["tempo"], 3), "bed_tail_s": round(tail, 2)}
        if not rep["length"]["ok"]:
            log.warning("%s segment is %.1fs, outside %g-%gs after fitting", ctx.get("kind"), dur, lo, hi)
    return rep


def jingle_only(stinger: Path, out: Path) -> float:
    """A pre-produced station ID / jingle / promo aired as-is (already at house loudness)."""
    if Path(stinger).suffix == out.suffix:
        shutil.copyfile(stinger, out)
    else:
        rj.final_level(Path(stinger), out)
    return rj.duration_s(out)
