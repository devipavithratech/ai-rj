"""Small dependency-free TF-IDF retrieval store."""
from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

_WORD_PATTERN = re.compile(r"[a-z0-9']+")


def tokenize(text: str) -> list[str]:
    return _WORD_PATTERN.findall(text.lower())


@dataclass
class KnowledgeDoc:
    id: str
    text: str
    metadata: dict[str, Any] = field(default_factory=dict)


class GenericVectorStore:
    """Domain-agnostic TF-IDF cosine-similarity knowledge store."""

    def __init__(self):
        self.docs: list[KnowledgeDoc] = []
        self._df: Counter = Counter()
        self._vecs: list[dict[str, float]] = []
        self._dirty = True

    def add(self, doc_id: str, text: str, **metadata: Any) -> None:
        self.docs.append(KnowledgeDoc(doc_id, text, metadata))
        self._dirty = True

    def add_many(self, items: list[tuple[str, str, dict[str, Any]]]) -> None:
        for doc_id, text, metadata in items:
            self.add(doc_id, text, **metadata)

    def _rebuild(self) -> None:
        self._df = Counter()
        term_counts = []
        for doc in self.docs:
            tf = Counter(tokenize(doc.text))
            term_counts.append(tf)
            self._df.update(tf.keys())

        n_docs = max(1, len(self.docs))
        self._vecs = []
        for tf in term_counts:
            vec = {}
            for term, count in tf.items():
                idf = math.log((n_docs + 1) / (self._df[term] + 1)) + 1
                vec[term] = (1 + math.log(count)) * idf
            norm = math.sqrt(sum(value * value for value in vec.values())) or 1.0
            self._vecs.append({term: value / norm for term, value in vec.items()})
        self._dirty = False

    def search(self, query: str, k: int = 3, min_score: float = 0.05) -> list[dict[str, Any]]:
        if self._dirty:
            self._rebuild()
        if not self.docs:
            return []

        query_tf = Counter(tokenize(query))
        n_docs = max(1, len(self.docs))
        query_vec = {}
        for term, count in query_tf.items():
            idf = math.log((n_docs + 1) / (self._df.get(term, 0) + 1)) + 1
            query_vec[term] = (1 + math.log(count)) * idf
        query_norm = math.sqrt(sum(value * value for value in query_vec.values())) or 1.0
        query_vec = {term: value / query_norm for term, value in query_vec.items()}

        scored = []
        for doc, doc_vec in zip(self.docs, self._vecs):
            score = sum(query_vec.get(term, 0.0) * weight for term, weight in doc_vec.items())
            if score >= min_score:
                scored.append((score, doc))
        scored.sort(key=lambda item: item[0], reverse=True)
        return [
            {"id": doc.id, "text": doc.text, "score": round(score, 4), **doc.metadata}
            for score, doc in scored[:k]
        ]
