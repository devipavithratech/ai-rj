"""Emotion / pace -> voice presets with micro-variation (ENG-033), and inline emotion tags.

A script has one emotion (the LLM's / the program's) and pace (slow|normal|fast). Each emotion maps to
a distinct preset; on top of that every line gets rate jitter of +/-3 % and pause jitter of +/-15 %
so consecutive links never share one flat cadence.

Inline tags change the emotion part-way through a script, in English or Tamil, and add pauses:
    "[excited] வணக்கம் சென்னை! [calm] இப்போ ஒரு மெலடி… [pause] [romantic] Kadhal song coming up."
  [<emotion>]          from here on (until the next tag), e.g. [happy] [sad] [உற்சாகம்] [அமைதி]
  [pause] [pause 800ms] [pause 1.5s]   a silence (default 500 ms, capped at 1500 ms)
Tags are never spoken; unknown [words] are dropped too (and logged) so they are never read out.

Vendor string mapping (edge-tts has no SSML, only Communicate(rate=, pitch=, volume=)):
  rate 1.08        -> "+8%"
  pitch +1 st      -> "+12Hz"   (1 semitone = 2**(1/12) - 1 = 5.9 % of a ~200 Hz speaking voice)
  volume +1 dB     -> "+12%"    (amplitude ratio 10**(dB/20) - 1)
"""
from __future__ import annotations

import logging
import random
import re
from dataclasses import dataclass

log = logging.getLogger("tts.prosody")

EMOTION_PRESETS: dict[str, dict] = {
    #               rate mult      pitch (st)        volume (dB)        azure style            pause after a sentence (ms)
    "warm":       {"rate": 1.00, "pitch_st": 0.5, "volume_db": 0.0, "style": "friendly", "pause_ms": 300},
    "excited":    {"rate": 1.08, "pitch_st": 1.5, "volume_db": 1.0, "style": "excited", "pause_ms": 180},
    "happy":      {"rate": 1.05, "pitch_st": 1.2, "volume_db": 0.5, "style": "cheerful", "pause_ms": 220},
    "energetic":  {"rate": 1.12, "pitch_st": 2.0, "volume_db": 1.5, "style": "excited", "pause_ms": 150},
    "playful":    {"rate": 1.05, "pitch_st": 1.0, "volume_db": 0.5, "style": "cheerful", "pause_ms": 240},
    "surprised":  {"rate": 1.06, "pitch_st": 2.5, "volume_db": 1.0, "style": "excited", "pause_ms": 220},
    "calm":       {"rate": 0.93, "pitch_st": -1.0, "volume_db": -1.0, "style": "calm", "pause_ms": 450},
    "romantic":   {"rate": 0.92, "pitch_st": -0.5, "volume_db": -1.0, "style": "gentle", "pause_ms": 480},
    "nostalgic":  {"rate": 0.92, "pitch_st": -0.5, "volume_db": -1.0, "style": "empathetic", "pause_ms": 500},
    "sad":        {"rate": 0.88, "pitch_st": -1.5, "volume_db": -2.0, "style": "sad", "pause_ms": 550},
    "devotional": {"rate": 0.88, "pitch_st": -1.0, "volume_db": -1.0, "style": "calm", "pause_ms": 550},
    "serious":    {"rate": 0.96, "pitch_st": -1.0, "volume_db": 0.0, "style": "serious", "pause_ms": 350},
    "news":       {"rate": 1.00, "pitch_st": 0.0, "volume_db": 0.0, "style": "newscast", "pause_ms": 300},
    "mysterious": {"rate": 0.88, "pitch_st": -2.0, "volume_db": -2.0, "style": "whispering", "pause_ms": 600},
    "whisper":    {"rate": 0.90, "pitch_st": -1.5, "volume_db": -4.0, "style": "whispering", "pause_ms": 450},
}
EMOTIONS: tuple[str, ...] = tuple(EMOTION_PRESETS)
# Other words accepted in tags / settings (English and Tamil) -> the preset they mean.
EMOTION_ALIASES: dict[str, str] = {
    "friendly": "warm", "neutral": "warm", "cheerful": "happy", "joy": "happy", "fun": "playful",
    "hype": "energetic", "energy": "energetic", "love": "romantic", "soft": "whisper", "whispering": "whisper",
    "formal": "news", "newscast": "news", "spiritual": "devotional", "bhakti": "devotional", "sorrow": "sad",
    "relaxed": "calm", "gentle": "calm", "shock": "surprised", "wow": "surprised",
    "அன்பு": "warm", "உற்சாகம்": "excited", "மகிழ்ச்சி": "happy", "சந்தோஷம்": "happy", "குறும்பு": "playful",
    "ஆச்சரியம்": "surprised", "அமைதி": "calm", "காதல்": "romantic", "நினைவு": "nostalgic", "சோகம்": "sad",
    "பக்தி": "devotional", "தீவிரம்": "serious", "செய்தி": "news", "மர்மம்": "mysterious", "மெதுவாக": "whisper",
}
NEUTRAL = {"rate": 1.0, "pitch_st": 0.0, "volume_db": 0.0, "style": None, "pause_ms": 300}
PACE_RATES = {"slow": 0.92, "normal": 1.0, "fast": 1.08}

RATE_JITTER = 0.03
PAUSE_JITTER = 0.15
RATE_LIMITS = (0.75, 1.35)


def normalize(emotion: str | None) -> str | None:
    """A preset name for an emotion or alias (any case, English or Tamil), else None."""
    e = (emotion or "").strip().lower()
    if e in EMOTION_PRESETS:
        return e
    return EMOTION_ALIASES.get(e)


def preset(emotion: str | None) -> dict:
    return EMOTION_PRESETS.get(normalize(emotion) or "", NEUTRAL)


# --------------------------------------------------------------------------- #
# Inline tags: "[excited] ... [pause 800ms] [calm] ..."
# --------------------------------------------------------------------------- #

TAG = re.compile(r"\[\s*([^\[\]\d\s][^\[\]]{0,30}?)\s*\]")
_PAUSE = re.compile(r"^pause(?:\s+(\d+(?:\.\d+)?)\s*(ms|s)?)?$", re.I)
PAUSE_DEFAULT_MS = 500
PAUSE_MAX_MS = 1500          # audio QA flags silences over 2 s


@dataclass
class Run:
    """A stretch of script spoken with one emotion, then `pause_after_ms` of silence."""
    text: str
    emotion: str | None
    pause_after_ms: int = 0


def _pause_ms(m: re.Match) -> int:
    if not m.group(1):
        return PAUSE_DEFAULT_MS
    v = float(m.group(1)) * (1000 if (m.group(2) or "ms").lower() == "s" else 1)
    return int(min(PAUSE_MAX_MS, max(0, v)))


def has_tags(text: str | None) -> bool:
    return bool(text) and TAG.search(text) is not None


def parse_tags(text: str, default: str | None = None) -> list[Run]:
    """Split a tagged script into runs. Text before the first tag uses `default`. Empty runs carry only
    their pause (added to the previous run). Unknown tags are dropped (never read out)."""
    runs: list[Run] = []
    emotion, pos = normalize(default) or default, 0

    def push(chunk: str, pause: int = 0):
        chunk = re.sub(r"\s+", " ", chunk).strip()
        if chunk:
            if runs and runs[-1].emotion == emotion and runs[-1].pause_after_ms == 0:
                runs[-1].text += " " + chunk            # same emotion, no pause between: one run
            else:
                runs.append(Run(chunk, emotion))
        if pause:
            if runs:
                runs[-1].pause_after_ms = min(PAUSE_MAX_MS, runs[-1].pause_after_ms + pause)
            else:
                runs.append(Run("", emotion, pause))    # a leading pause

    for m in TAG.finditer(text):
        word = m.group(1).strip()
        pm = _PAUSE.match(word)
        if pm:
            push(text[pos:m.start()], _pause_ms(pm))
        else:
            push(text[pos:m.start()])
            e = normalize(word)
            if e:
                emotion = e
            else:
                log.warning("unknown tag [%s] dropped (emotions: %s)", word, ", ".join(EMOTIONS))
        pos = m.end()
    push(text[pos:])
    return runs or [Run("", emotion)]


def strip_tags(text: str | None) -> str:
    """The words a listener hears: the script without any [tags]."""
    if not text:
        return text or ""
    return re.sub(r"\s+", " ", TAG.sub(" ", text)).strip()


def prosody_for(profile, emotion: str | None, pace: str | None, rng: random.Random | None = None,
                *, jitter: float = RATE_JITTER) -> tuple[float, float]:
    """(rate multiplier, pitch in semitones) for one line. jitter=0 disables micro-variation."""
    rng = rng or random
    p = preset(emotion)
    rate = profile.rate * p["rate"] * PACE_RATES.get((pace or "normal").lower(), 1.0)
    if jitter:
        rate *= 1 + rng.uniform(-jitter, jitter)
    rate = min(max(rate, RATE_LIMITS[0]), RATE_LIMITS[1])
    return round(rate, 4), round(profile.pitch_st + p["pitch_st"], 2)


def vary_pauses(pauses_ms: list[int] | None, rng: random.Random | None = None,
                *, jitter: float = PAUSE_JITTER) -> list[int]:
    rng = rng or random
    return [max(0, int(round(p * (1 + rng.uniform(-jitter, jitter))))) for p in (pauses_ms or [])]


def default_pauses(n_sentences: int, emotion: str | None) -> list[int]:
    """Pauses when the LLM gave none: the preset's gap after every sentence but the last."""
    return [preset(emotion)["pause_ms"]] * max(0, n_sentences - 1)


def apply(profile, emotion: str | None, pace: str | None, pauses_ms: list[int] | None, n_sentences: int,
          rng: random.Random | None = None, *, jitter: bool = True):
    """Return (effective VoiceProfile, varied pauses). The effective profile is what engines render literally."""
    from dataclasses import replace
    rate, pitch = prosody_for(profile, emotion, pace, rng, jitter=RATE_JITTER if jitter else 0.0)
    p = preset(emotion)
    pauses = pauses_ms if pauses_ms is not None else default_pauses(n_sentences, emotion)
    pauses = vary_pauses(pauses, rng, jitter=PAUSE_JITTER if jitter else 0.0)
    eff = replace(profile, rate=rate, pitch_st=pitch, volume_db=profile.volume_db + p["volume_db"],
                  style=profile.style or p["style"])
    return eff, pauses


# vendor string helpers ------------------------------------------------------ #

def edge_rate(rate: float) -> str:
    return f"{round((rate - 1) * 100):+d}%"


def edge_pitch(pitch_st: float) -> str:
    return f"{round(pitch_st * 12):+d}Hz"


def edge_volume(volume_db: float) -> str:
    pct = round((10 ** (volume_db / 20) - 1) * 100)
    return f"{max(-50, min(50, pct)):+d}%"


def ssml_rate(rate: float) -> str:
    return f"{round(rate * 100)}%"


def ssml_pitch(pitch_st: float) -> str:
    return f"{pitch_st:+.1f}st"


def ssml_volume(volume_db: float) -> str:
    return f"{volume_db:+.1f}dB"
