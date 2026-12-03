"""Unicode normalisation used before any matching (ENG-138): NFKC, invisible characters, homoglyphs,
leetspeak and letter-spacing tricks ("f.u.c.k", "f u c k") all collapse to a plain form."""
from __future__ import annotations

import re
import unicodedata

# Zero-width / invisible / bidi-control characters. ZWJ/ZWNJ are legitimate inside Indic words, so
# they are only removed for matching (normalize), never from text that is sent to the LLM.
_INVISIBLE_ALWAYS = "​⁠⁡⁢⁣⁤﻿­᠎͏" \
                    "‪‫‬‭‮⁦⁧⁨⁩‎‏"
_JOINERS = "‌‍"
_INVISIBLE_RE = re.compile(f"[{_INVISIBLE_ALWAYS}]")
_INVISIBLE_ALL_RE = re.compile(f"[{_INVISIBLE_ALWAYS}{_JOINERS}]")

# Cyrillic / Greek letters that look like Latin ones.
_HOMOGLYPHS = str.maketrans({
    "а": "a", "е": "e", "о": "o", "р": "p", "с": "c", "у": "y", "х": "x", "і": "i", "ј": "j", "ѕ": "s",
    "к": "k", "м": "m", "н": "h", "т": "t", "в": "b", "ԁ": "d", "ӏ": "l", "ɡ": "g",
    "А": "A", "Е": "E", "О": "O", "Р": "P", "С": "C", "У": "Y", "Х": "X", "І": "I", "Ј": "J", "Ѕ": "S",
    "К": "K", "М": "M", "Н": "H", "Т": "T", "В": "B",
    "ο": "o", "α": "a", "ε": "e", "ι": "i", "κ": "k", "ν": "v", "ρ": "p", "τ": "t", "υ": "u", "χ": "x",
    "Ο": "O", "Α": "A", "Ε": "E", "Ι": "I", "Κ": "K", "Ν": "N", "Ρ": "P", "Τ": "T", "Υ": "Y", "Χ": "X",
    "Β": "B", "Μ": "M", "Ζ": "Z", "Η": "H",
})
_LEET = str.maketrans({"0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "7": "t", "@": "a", "$": "s",
                       "!": "i", "|": "l"})
_LATIN = re.compile(r"[A-Za-z]")
_CONFUSABLE = re.compile(r"[Ͱ-ϿЀ-ӿԀ-ԯɡ]")
_WORD = re.compile(r"\S+")
# Single letters separated by 1-3 punctuation/space characters: "f.u.c.k", "f u c k", "f-u-c-k".
_SPACED = re.compile(r"(?<![^\W\d_])(?:[^\W\d_][\W_]{1,3}){2,}[^\W\d_](?![^\W\d_])")


def strip_invisible(s: str, *, keep_joiners: bool = True) -> str:
    return (_INVISIBLE_RE if keep_joiners else _INVISIBLE_ALL_RE).sub("", s)


def fold_homoglyphs(s: str) -> str:
    """Replace Cyrillic/Greek look-alikes only inside words that also contain Latin letters (or are
    entirely made of confusables next to Latin text), so real Russian/Greek text is left alone."""
    def fix(m: re.Match) -> str:
        w = m.group(0)
        if _CONFUSABLE.search(w) and (_LATIN.search(w) or _LATIN.search(s)):
            return w.translate(_HOMOGLYPHS)
        return w
    return _WORD.sub(fix, s)


def nfkc(s: str) -> str:
    return unicodedata.normalize("NFKC", s)


def clean(s: str) -> str:
    """Display-safe normalisation for text that will be shown or sent onward (keeps ZWJ/ZWNJ)."""
    return fold_homoglyphs(strip_invisible(nfkc(s)))


def normalize(s: str) -> str:
    """Matching form: NFKC, all invisible chars removed, homoglyphs folded, casefolded, spaces squeezed."""
    s = fold_homoglyphs(strip_invisible(nfkc(s), keep_joiners=False))
    return re.sub(r"\s+", " ", s).casefold().strip()


def despace(s: str) -> str:
    """Join letter-spaced words: 'f u c k' -> 'fuck'."""
    return _SPACED.sub(lambda m: re.sub(r"[\W_]", "", m.group(0)), s)


def match_variants(s: str) -> list[str]:
    """All forms worth matching against a blocklist (normalised, de-leeted, de-spaced)."""
    base = normalize(s)
    out = [base]
    for v in (despace(base), base.translate(_LEET), despace(base.translate(_LEET))):
        if v not in out:
            out.append(v)
    return out
