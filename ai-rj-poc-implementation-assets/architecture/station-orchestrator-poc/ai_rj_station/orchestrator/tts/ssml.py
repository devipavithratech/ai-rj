"""SSML builder and pronunciation lexicon (ENG-032).

Lexicon file (YAML or JSON, one per language, e.g. content/voices/lexicon.en-IN.yaml):
    Ilaiyaraaja: "Ilaiya raaja"                    # plain string -> <sub alias="...">
    Chennai: {phoneme: "ˈtʃɛnnaɪ", alphabet: ipa}  # -> <phoneme alphabet="ipa" ph="...">
    AR Rahman: {sub: "A. R. Rahman"}
Matching is whole-word and case-sensitive; longer entries win over shorter overlapping ones.
Engines without SSML get `apply_lexicon()` (substitutions only; phoneme-only entries pass unchanged).
"""
from __future__ import annotations

import json
import random
import re
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

from tts import prosody
from tts.base import split_sentences

SSML_NS = "http://www.w3.org/2001/10/synthesis"
MSTTS_NS = "https://www.w3.org/2001/mstts"


def load_lexicon(path: Path) -> dict:
    path = Path(path)
    if not path.exists():
        return {}
    text = path.read_text(encoding="utf-8")
    if path.suffix == ".json":
        data = json.loads(text)
    else:
        import yaml
        data = yaml.safe_load(text) or {}
    return {str(k): v for k, v in data.items()} if isinstance(data, dict) else {}


def _entry(value) -> dict:
    if isinstance(value, str):
        return {"sub": value}
    return dict(value or {})


def _pattern(lexicon: dict) -> re.Pattern | None:
    if not lexicon:
        return None
    keys = sorted(lexicon, key=len, reverse=True)
    return re.compile(r"(?<!\w)(" + "|".join(re.escape(k) for k in keys) + r")(?!\w)")


def apply_lexicon(text: str, lexicon: dict) -> str:
    """Plain-text substitution for engines that cannot take SSML."""
    pat = _pattern(lexicon)
    if not pat:
        return text
    return pat.sub(lambda m: _entry(lexicon[m.group(1)]).get("sub", m.group(1)), text)


def _markup(text: str, lexicon: dict, emphasis=()) -> str:
    """Escape text and wrap lexicon hits in <sub>/<phoneme>, emphasis words in <emphasis>."""
    words = dict(lexicon or {})
    for w in emphasis or ():
        words.setdefault(w, {"emphasis": True})
    pat = _pattern(words)
    if not pat:
        return escape(text)
    out, pos = [], 0
    for m in pat.finditer(text):
        out.append(escape(text[pos:m.start()]))
        word, e = m.group(1), _entry(words[m.group(1)])
        if e.get("phoneme"):
            frag = (f'<phoneme alphabet={quoteattr(e.get("alphabet", "ipa"))} '
                    f'ph={quoteattr(e["phoneme"])}>{escape(word)}</phoneme>')
        elif e.get("sub"):
            frag = f'<sub alias={quoteattr(e["sub"])}>{escape(word)}</sub>'
        else:
            frag = escape(word)
        if e.get("emphasis") or word in (emphasis or ()):
            frag = f'<emphasis level="moderate">{frag}</emphasis>'
        out.append(frag)
        pos = m.end()
    out.append(escape(text[pos:]))
    return "".join(out)


def build_ssml(text: str, profile, *, emotion: str | None = None, pace: str | None = None,
               pauses_after_ms: list[int] | None = None, rng: random.Random | None = None, jitter: bool = True,
               emphasis=(), include_style: bool = True) -> str:
    """Valid, escaped SSML 1.0 (+ mstts:express-as when the profile/emotion has a style).

    emotion/pace map to presets via tts.prosody; jitter=False with emotion=None renders the profile
    literally (what engines do with the router's already-varied effective profile)."""
    sents = split_sentences(text) or [text]
    eff, pauses = prosody.apply(profile, emotion, pace, pauses_after_ms, len(sents), rng, jitter=jitter)
    body = []
    for i, s in enumerate(sents):
        body.append(_markup(s, eff.lexicon, emphasis))
        if i < len(pauses) and pauses[i] > 0:
            body.append(f'<break time="{pauses[i]}ms"/>')
    inner = (f'<prosody rate="{prosody.ssml_rate(eff.rate)}" pitch="{prosody.ssml_pitch(eff.pitch_st)}" '
             f'volume="{prosody.ssml_volume(eff.volume_db)}">{" ".join(body)}</prosody>')
    if include_style and eff.style:
        inner = f"<mstts:express-as style={quoteattr(eff.style)}>{inner}</mstts:express-as>"
    return (f'<speak version="1.0" xmlns="{SSML_NS}" xmlns:mstts="{MSTTS_NS}" xml:lang={quoteattr(eff.language)}>'
            f"<voice name={quoteattr(eff.voice)}>{inner}</voice></speak>")
