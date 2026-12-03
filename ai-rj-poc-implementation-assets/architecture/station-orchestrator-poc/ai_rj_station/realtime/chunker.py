"""Sentence chunker for streaming LLM tokens (ENG-082).

TTS sounds natural only on whole sentences / clauses, but waiting for the full reply costs
seconds. The chunker emits a "speakable" chunk as soon as one is complete:

  * sentence ends: . ! ? … and the Indic danda । / double danda ॥ (plus any closing quotes);
  * a period is NOT an end after a known abbreviation (Dr., Mr., e.g., Rs., p.m.), a single-letter
    initial ("A. R. Rahman") or inside a number ("3.5") - a candidate end needs following whitespace,
    so an end-of-buffer "." waits one token for disambiguation;
  * short sentences are merged until `min_chars` (the very first chunk only needs
    `first_min_chars`, because time-to-first-audio is what the caller hears);
  * a long run without a sentence end is cut at the last clause mark (, ; : —) once it reaches
    `clause_chars`, and hard-cut at a word boundary at `max_chars`.
"""
from __future__ import annotations

import re
from typing import AsyncIterator, Iterable

TERMINATORS = ".!?…।॥"
UNAMBIGUOUS = "।॥"                 # danda never appears inside numbers/abbreviations
CLAUSE_MARKS = ",;:—–"
CLOSERS = "\"')]}”’»"
ABBREVIATIONS = {
    "mr", "mrs", "ms", "dr", "prof", "sr", "jr", "st", "vs", "e.g", "i.e", "no", "nos", "rs", "a.m", "p.m",
    "approx", "dept", "mt", "ft", "govt", "lt", "col", "gen", "capt", "sgt", "fig", "vol", "ltd", "inc",
    "co", "smt", "shri", "sri", "er",
}
_WORD_BEFORE = re.compile(r"([A-Za-z][A-Za-z.]*)$")


def _is_abbreviation(buf: str, dot: int) -> bool:
    m = _WORD_BEFORE.search(buf[:dot])
    if not m:
        return False
    word = m.group(1)
    if len(word) == 1 and word.isupper():          # initial: "A. R. Rahman"
        return True
    return word.lower() in ABBREVIATIONS


def sentence_ends(buf: str) -> list[int]:
    """Indices just past each unambiguous sentence end in `buf` (end-of-buffer ends excluded)."""
    ends, i, n = [], 0, len(buf)
    while i < n:
        ch = buf[i]
        if ch == "\n":
            ends.append(i + 1)
            i += 1
            continue
        if ch not in TERMINATORS:
            i += 1
            continue
        j = i + 1
        while j < n and (buf[j] in TERMINATORS or buf[j] in CLOSERS):
            j += 1
        if j >= n:
            break                                       # need the next character to decide
        if buf[j].isspace() or ch in UNAMBIGUOUS:
            if not (ch == "." and j == i + 1 and _is_abbreviation(buf, i)):
                ends.append(j)
        i = j
    return ends


class SentenceChunker:
    def __init__(self, min_chars: int = 20, max_chars: int = 220, clause_chars: int = 90, first_min_chars: int = 4):
        if not 0 < first_min_chars <= min_chars < clause_chars <= max_chars:
            raise ValueError("need 0 < first_min_chars <= min_chars < clause_chars <= max_chars")
        self.min_chars, self.max_chars = min_chars, max_chars
        self.clause_chars, self.first_min_chars = clause_chars, first_min_chars
        self._buf = ""
        self.emitted = 0

    def _cut(self) -> int | None:
        buf = self._buf
        need = self.first_min_chars if self.emitted == 0 else self.min_chars
        for e in sentence_ends(buf):
            if len(buf[:e].strip()) >= need:
                if e <= self.max_chars:
                    return e
                break
        if len(buf) >= self.clause_chars:
            limit = min(len(buf) - 1, self.max_chars)
            for p in range(limit - 1, need - 1, -1):
                if buf[p] in CLAUSE_MARKS and buf[p + 1].isspace():
                    return p + 1
        if len(buf) > self.max_chars:
            sp = buf.rfind(" ", need, self.max_chars)
            return sp if sp > 0 else self.max_chars
        return None

    def _take(self, cut: int) -> str:
        chunk, self._buf = self._buf[:cut].strip(), self._buf[cut:].lstrip()
        if chunk:
            self.emitted += 1
        return chunk

    def feed(self, text: str) -> list[str]:
        """Add streamed text; return the chunks that are now complete (possibly none)."""
        self._buf += text
        out = []
        while (cut := self._cut()) is not None:
            chunk = self._take(cut)
            if chunk:
                out.append(chunk)
        return out

    def flush(self) -> list[str]:
        """End of the LLM stream: return everything left (split at max_chars if needed)."""
        out = self.feed("")
        while self._buf.strip():
            if len(self._buf) > self.max_chars:
                sp = self._buf.rfind(" ", 1, self.max_chars)
                out.append(self._take(sp if sp > 0 else self.max_chars))
            else:
                out.append(self._take(len(self._buf)))
        self._buf = ""
        return [c for c in out if c]

    def reset(self) -> None:
        self._buf, self.emitted = "", 0


def chunk_text(tokens: Iterable[str], **kw) -> list[str]:
    ch = SentenceChunker(**kw)
    out = []
    for t in tokens:
        out += ch.feed(t)
    return out + ch.flush()


async def achunk(tokens: AsyncIterator[str], chunker: SentenceChunker | None = None) -> AsyncIterator[str]:
    ch = chunker or SentenceChunker()
    async for t in tokens:
        for c in ch.feed(t):
            yield c
    for c in ch.flush():
        yield c
