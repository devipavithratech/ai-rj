"""Fact check vs context (ENG-053): every entity and number in a script must be grounded in the context.

Entity extraction is pluggable. The default `HeuristicExtractor` finds capitalised word runs and
acronyms while skipping sentence-initial common words, greetings, days and months. If spaCy and a model
are installed, `set_extractor(SpacyExtractor())` (or env RJ_NER=spacy) swaps in real NER."""
from __future__ import annotations

import json
import logging
import os
import re
from typing import Protocol

from guardrails.normalize import nfkc, strip_invisible

log = logging.getLogger("guardrails.factcheck")

# Words that may appear capitalised without being a named entity (sentence starts, greetings, radio talk).
COMMON = set("""
a an the and or but so yet nor for of in on at to from by with without about into onto over under after before
up down out off again then than too very just also only even still now here there where when while what who whom
whose which why how all any both each few more most other some such no not own same can will would should could
may might must shall do does did done doing be am is are was were been being have has had having get got let lets
i me my mine myself we us our ours you your yours yourself yourselves he him his she her hers it its they them their
this that these those it's i'm you're we're they're he's she's that's there's here's what's who's let's don't
can't won't isn't aren't wasn't didn't doesn't i'll you'll we'll i've you've we've i'd you'd
yes yeah yep nope ok okay oh ah wow hey hi hello hiya howdy namaste vanakkam welcome good great nice lovely
morning afternoon evening night tonight today tomorrow yesterday weekend noon midnight dawn sunrise sunset
monday tuesday wednesday thursday friday saturday sunday
january february march april may june july august september october november december
spring summer autumn winter monsoon rain rainy sunny cloudy partly clear humid hot cold warm cool breezy windy
stormy foggy misty drizzle showers thunder degrees weather temperature forecast skies sky
coming next up now playing listen listening stay tuned keep right back ahead later soon time clock
song songs track tracks tune tunes music melody beat beats rhythm vibe vibes groove hit hits classic classics
favourite favorite favourites favorites request requests dedication dedications shout shout-out shoutout
birthday anniversary congratulations congrats happy cheers thanks thank love lots best wishes wish luck
dear friends friend folks everyone everybody listeners listener night owls owls owl family fam guys people
radio station show fm live on-air air studio host rj dj mic
here's there's that's what's it's let's
first last another one two three four five six seven eight nine ten
make sure enjoy relax sit chill dance sing smile rock roll turn crank volume loud
remember imagine picture think feel know see hear believe trust check catch start begin finish end
little big new old young fresh sweet soft gentle smooth bright dreamy mellow upbeat energetic calm playful
excited warm wonderful beautiful brilliant awesome amazing fantastic perfect easy
cup coffee tea chai breakfast lunch dinner drive commute traffic road home work office school
fun fact facts trivia story stories news headline headlines today's tonight's
according apparently meanwhile also plus finally next coming stay did does didn't send want wants take takes
tell share join call text grab bring give go going went come came say says said ask asks talk talking
please well right alright sure indeed actually honestly basically speaking quick quickly don't do
here's there's we'll we've you'll that'll don't didn't won't let's who'd
reports report reported report says sources source update updates latest breaking local
something anything nothing everything someone anyone somewhere everywhere know did ever never always often
special guest guests caller callers message messages wishing wishes greetings
question questions answer answers thoughts plans plan idea ideas tips topic topics
""".split())
CONNECTORS = {"of", "the", "and", "de", "la", "le", "van", "von", "da", "del", "&", "'n'", "n", "y"}
_SENT_SPLIT = re.compile(r"(?<=[.!?:;—–\n])\s+|\s+[-—–]\s+")
_TOKEN = re.compile(r"[^\W\d_][\w'’&.-]*|&")


class EntityExtractor(Protocol):
    def extract(self, text: str) -> set[str]: ...


def _strip_poss(tok: str) -> str:
    return re.sub(r"['’]s$", "", tok).rstrip(".-'’")


def _is_cap(tok: str) -> bool:
    return tok[:1].isupper()


def _is_acronym(tok: str) -> bool:
    t = tok.replace(".", "")
    return len(t) >= 2 and t.isupper() and t.isalpha()


class HeuristicExtractor:
    """Capitalised runs ("The Synthetic Sparrows", "Taylor Swift", "Chennai") and acronyms ("BBC")."""
    name = "heuristic"

    def __init__(self, extra_common=()):
        self.common = COMMON | {w.casefold() for w in extra_common}

    def _common(self, tok: str) -> bool:
        return _strip_poss(tok).casefold() in self.common or tok.casefold() in self.common

    def extract(self, text: str) -> set[str]:
        ents: set[str] = set()
        text = strip_invisible(nfkc(text or ""), keep_joiners=False)
        for sent in _SENT_SPLIT.split(text):
            toks = _TOKEN.findall(sent)
            i = 0
            while i < len(toks):
                if not (_is_cap(toks[i]) or _is_acronym(toks[i])):
                    i += 1
                    continue
                j = i + 1
                while j < len(toks):
                    if _is_cap(toks[j]):
                        j += 1
                        continue
                    k = j   # a run may continue across connectors: "Arjun and the Waves", "Bay of Bengal"
                    while k < len(toks) and toks[k].casefold() in CONNECTORS and not _is_cap(toks[k]):
                        k += 1
                    if k > j and k < len(toks) and _is_cap(toks[k]):
                        j = k
                        continue
                    break
                run = toks[i:j]
                # drop leading/trailing common words and connectors ("Good morning", "Here's X")
                while run and (self._common(run[0]) or run[0].casefold() in CONNECTORS) and not _is_acronym(run[0]):
                    run = run[1:]
                while run and (self._common(run[-1]) or run[-1].casefold() in CONNECTORS) and not _is_acronym(run[-1]):
                    run = run[:-1]
                if run and not (len(run) == 1 and run[0] in ("I", "A")):
                    ents.add(" ".join(_strip_poss(t) for t in run))
                i = j
        return {e for e in ents if e}


class SpacyExtractor:
    """spaCy NER (optional dependency). Raises ImportError/OSError at construction if unavailable."""
    name = "spacy"
    LABELS = {"PERSON", "ORG", "GPE", "LOC", "EVENT", "WORK_OF_ART", "NORP", "FAC", "PRODUCT"}

    def __init__(self, model: str | None = None):
        import spacy
        self.nlp = spacy.load(model or os.environ.get("RJ_SPACY_MODEL", "en_core_web_sm"))

    def extract(self, text: str) -> set[str]:
        return {_strip_poss(e.text.strip()) for e in self.nlp(text).ents if e.label_ in self.LABELS}


_extractor: EntityExtractor | None = None


def get_extractor() -> EntityExtractor:
    global _extractor
    if _extractor is None:
        if os.environ.get("RJ_NER", "heuristic").lower() == "spacy":
            try:
                _extractor = SpacyExtractor()
            except Exception as e:
                log.warning("spaCy NER unavailable (%s); using heuristic extractor", e)
        if _extractor is None:
            _extractor = HeuristicExtractor()
    return _extractor


def set_extractor(extractor: EntityExtractor | None) -> None:
    """Install a custom extractor (None resets to the default on next use)."""
    global _extractor
    _extractor = extractor


def extract_entities(text: str) -> set[str]:
    return get_extractor().extract(text)


# --------------------------------------------------------------------------- #
# Grounding
# --------------------------------------------------------------------------- #

_UNGROUNDED_KEYS = ("recent_rj_lines",)   # earlier RJ output is not a source of truth


def ground_text(ctx: dict, allowed=()) -> str:
    """Everything the script may draw on, casefolded: the context minus earlier RJ lines, plus extras."""
    c = {k: v for k, v in (ctx or {}).items() if k not in _UNGROUNDED_KEYS}
    blob = json.dumps(c, ensure_ascii=False, default=str) + " " + " ".join(map(str, allowed))
    return re.sub(r"\s+", " ", nfkc(blob).replace("\\n", " ")).casefold()


def _tokens(s: str) -> set[str]:
    return {_strip_poss(t).casefold() for t in _TOKEN.findall(s)}


def unknown_entities(text: str, ctx: dict, allowed=()) -> list[str]:
    """Entities in `text` that appear nowhere in the context (or in `allowed`)."""
    ground = ground_text(ctx, allowed)
    gtoks = _tokens(ground)
    out = []
    for ent in sorted(extract_entities(text)):
        e = re.sub(r"\s+", " ", ent).casefold()
        if e in ground:
            continue
        toks = _tokens(e) - CONNECTORS
        if toks and all(t in gtoks or t in COMMON for t in toks):
            continue
        out.append(ent)
    return out


# --------------------------------------------------------------------------- #
# Numbers (digits and spelled-out English numbers)
# --------------------------------------------------------------------------- #

_UNITS = {w: i for i, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve thirteen "
                                       "fourteen fifteen sixteen seventeen eighteen nineteen".split())}
_TENS = {w: 10 * i for i, w in enumerate("_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()) if w != "_"}
_SCALES = {"hundred": 100, "thousand": 1000, "lakh": 100000, "lakhs": 100000, "million": 10 ** 6, "crore": 10 ** 7,
           "crores": 10 ** 7, "billion": 10 ** 9}
# Small number words are everyday speech ("this one", "two of us"); only these are treated as claims.
_CLAIM_WORDS = set(list(_UNITS)[11:]) | set(_TENS) | set(_SCALES)
_NUM_PHRASE = re.compile(r"\b(?:number\s+(?:one|two|three|four|five|six|seven|eight|nine|ten)|"
                         r"(?:(?:%s)(?:[\s-]+(?:%s|and))*))\b" % (
                             "|".join(sorted(set(_UNITS) | set(_TENS) | set(_SCALES), key=len, reverse=True)),
                             "|".join(sorted(set(_UNITS) | set(_TENS) | set(_SCALES), key=len, reverse=True))), re.I)


def _norm_digits(n: str) -> str:
    return n.lstrip("0") or "0"


def _words_value(words: list[str]) -> int | None:
    total, cur = 0, 0
    for w in words:
        if w in _UNITS:
            cur += _UNITS[w]
        elif w in _TENS:
            cur += _TENS[w]
        elif w == "hundred":
            cur = max(cur, 1) * 100
        elif w in _SCALES:
            total += max(cur, 1) * _SCALES[w]
            cur = 0
        elif w == "and":
            continue
        else:
            return None
    return total + cur


def invented_numbers(text: str, ctx: dict, allowed=()) -> list[str]:
    """Digits and spelled-out numbers in `text` that do not appear in the context. Leading zeros are
    ignored (07:42 == 7:42); "29 degrees" in context allows both "29" and "twenty-nine"."""
    ground = ground_text(ctx, allowed)
    nums = {_norm_digits(n) for n in re.findall(r"\d+", ground)}
    bad = [n for n in re.findall(r"\d+", nfkc(text)) if _norm_digits(n) not in nums]
    for m in _NUM_PHRASE.finditer(text):
        phrase = m.group(0).casefold()
        words = [w for w in re.split(r"[\s-]+", phrase) if w]
        if phrase.startswith("number "):
            words = words[1:]
        elif not any(w in _CLAIM_WORDS for w in words):
            continue
        if phrase in ground:
            continue
        value = _words_value(words)
        if value is not None and str(value) in nums:
            continue
        bad.append(m.group(0))
    return bad
