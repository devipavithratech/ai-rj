"""A minimal, dependency-free RAG index.

Real embedding models need a download from a host this sandbox can't reach, so this uses
TF-IDF + cosine similarity instead: deterministic, testable offline, and good enough for a
few hundred short documents (song facts, persona lines, trivia). Swap in a real embedding
model / vector DB (pgvector, Pinecone, ...) by replacing `TfidfIndex` — the retrieval
interface (`add`, `search`) is what the MCP tools and agents depend on, not the math inside.
"""
from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass, field

_WORD = re.compile(r"[a-z0-9']+")


def _tokenize(text: str) -> list[str]:
    return _WORD.findall(text.lower())


@dataclass
class Doc:
    id: str
    text: str
    metadata: dict = field(default_factory=dict)


class TfidfIndex:
    """Add documents, then search by cosine similarity over TF-IDF vectors."""

    def __init__(self):
        self.docs: list[Doc] = []
        self._df: Counter = Counter()          # document frequency per term
        self._vecs: list[dict[str, float]] = []
        self._dirty = True

    def add(self, doc_id: str, text: str, **metadata) -> None:
        self.docs.append(Doc(doc_id, text, metadata))
        self._dirty = True

    def add_many(self, items: list[tuple[str, str, dict]]) -> None:
        for doc_id, text, meta in items:
            self.add(doc_id, text, **meta)

    def _rebuild(self) -> None:
        self._df = Counter()
        term_counts = []
        for doc in self.docs:
            tf = Counter(_tokenize(doc.text))
            term_counts.append(tf)
            self._df.update(tf.keys())
        n = max(1, len(self.docs))
        self._vecs = []
        for tf in term_counts:
            vec = {}
            for term, count in tf.items():
                idf = math.log((n + 1) / (self._df[term] + 1)) + 1
                vec[term] = (1 + math.log(count)) * idf
            norm = math.sqrt(sum(v * v for v in vec.values())) or 1.0
            self._vecs.append({t: v / norm for t, v in vec.items()})
        self._dirty = False

    def search(self, query: str, k: int = 3, min_score: float = 0.05) -> list[dict]:
        if self._dirty:
            self._rebuild()
        if not self.docs:
            return []
        qtf = Counter(_tokenize(query))
        n = max(1, len(self.docs))
        qvec = {}
        for term, count in qtf.items():
            idf = math.log((n + 1) / (self._df.get(term, 0) + 1)) + 1
            qvec[term] = (1 + math.log(count)) * idf
        qnorm = math.sqrt(sum(v * v for v in qvec.values())) or 1.0
        qvec = {t: v / qnorm for t, v in qvec.items()}

        scored = []
        for doc, dvec in zip(self.docs, self._vecs):
            score = sum(qvec.get(t, 0.0) * w for t, w in dvec.items())
            if score >= min_score:
                scored.append((score, doc))
        scored.sort(key=lambda x: x[0], reverse=True)
        return [{"id": d.id, "text": d.text, "score": round(s, 4), **d.metadata}
                for s, d in scored[:k]]


def build_station_knowledge_base(tracks=None, persona_lines=None, trivia=None) -> TfidfIndex:
    """Seed a RAG index from the station's own knowledge sources:
    song facts (per track, from the library), the persona bible, and a small trivia corpus.
    This is what keeps the agents grounded — they retrieve facts instead of inventing them.
    """
    idx = TfidfIndex()
    for track in tracks or []:
        for i, fact in enumerate(getattr(track, "facts", []) or []):
            idx.add(f"track:{track.title}:{i}", fact, kind="song_fact",
                    title=track.title, artist=track.artist)
    for i, line in enumerate(persona_lines or []):
        idx.add(f"persona:{i}", line, kind="persona")
    for i, fact in enumerate(trivia or []):
        idx.add(f"trivia:{i}", fact, kind="trivia")
    return idx


DEFAULT_PERSONA_LINES = [
    "RJ Nila is a warm, witty AI radio host who speaks in short, natural spoken sentences.",
    "RJ Nila never claims to be human and discloses being an AI host when asked directly.",
    "RJ Nila avoids politics, medical or financial advice, and profanity on air.",
]

DEFAULT_TRIVIA = [
    "The station's playout engine keeps roughly ten minutes of finished audio queued so a slow AI call never causes dead air.",
    "Loudness on this station is normalised to -16 LUFS so switching between songs and voice breaks never causes a jarring volume jump.",
]
