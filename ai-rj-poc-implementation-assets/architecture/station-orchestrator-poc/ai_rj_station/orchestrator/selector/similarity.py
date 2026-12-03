"""'Songs that feel like this one' (ENG-103): fixed-length feature vectors + cosine similarity.

PoC: vectors are built from catalogue metadata (energy, tempo, popularity, mood, language, genre,
era, tags) so they work on any sidecar. Ingest (`ingest.py --db`) stores them per track via
`Store.upsert_embedding` (model MODEL). On PostgreSQL with pgvector they live in
`track_embeddings.embedding vector(DIM)` (HNSW cosine index, migration 0002) and
`Store.similar_tracks` runs `ORDER BY embedding <=> :query`; elsewhere it falls back to the same
cosine in Python. Production: swap `feature_vector` for an audio embedding (e.g. CLAP / OpenL3)
under a new model name + migration for its dimension.

The selector uses a similarity function as an optional scoring input (`RuleSelector.pick(like=track)`):
`similarity(a, b)` (pure metadata) by default, or `StoreSimilarity(store)` for stored embeddings.
"""
from __future__ import annotations

import zlib

import numpy as np

MOODS = ("upbeat", "energetic", "happy", "romantic", "calm", "chill", "melancholic", "dreamy")
HASH_BUCKETS = 8
DIM = 4 + len(MOODS) + 3 * HASH_BUCKETS       # 36 == models.db.EMBEDDING_DIM (pgvector column size)
MODEL = "meta-v1"


def _bucket(vec: np.ndarray, offset: int, value, weight: float = 1.0) -> None:
    if value:
        vec[offset + zlib.crc32(str(value).lower().encode()) % HASH_BUCKETS] += weight


def feature_vector(track) -> np.ndarray:
    """Unit-length float vector of size DIM for a Track-like object (missing fields -> neutral)."""
    v = np.zeros(DIM, dtype=np.float64)
    energy = getattr(track, "energy", None)
    bpm = getattr(track, "bpm", None)
    year = getattr(track, "year", None)
    v[0] = 2.0 * (energy if energy is not None else 0.5)
    v[1] = 2.0 * (np.clip((bpm - 60) / 120, 0, 1) if bpm else 0.5)
    v[2] = 0.5 * float(getattr(track, "popularity", 0.5) or 0.5)
    v[3] = np.clip((year - 1960) / 70, 0, 1) if year else 0.5
    mood = (getattr(track, "mood", "") or "").lower()
    if mood in MOODS:
        v[4 + MOODS.index(mood)] = 1.5
    base = 4 + len(MOODS)
    _bucket(v, base, getattr(track, "language", None), 1.5)
    _bucket(v, base + HASH_BUCKETS, getattr(track, "genre", None), 1.0)
    for tag in getattr(track, "tags", None) or []:
        _bucket(v, base + 2 * HASH_BUCKETS, tag, 0.5)
    n = np.linalg.norm(v)
    return v / n if n else v


def similarity(a, b) -> float:
    """Cosine similarity of two tracks' feature vectors (0..1 here since all features are >= 0)."""
    return float(np.dot(feature_vector(a), feature_vector(b)))


def similar(track, tracks, k: int = 5) -> list[tuple[object, float]]:
    """Top-k most similar other tracks, as (track, score) sorted by score descending."""
    others = [t for t in tracks if str(getattr(t, "path", id(t))) != str(getattr(track, "path", id(track)))]
    if not others:
        return []
    q = feature_vector(track)
    mat = np.stack([feature_vector(t) for t in others])
    scores = mat @ q
    order = np.argsort(-scores, kind="stable")[:k]
    return [(others[i], round(float(scores[i]), 4)) for i in order]


def embed(track) -> list[float]:
    """The stored embedding for a track (plain floats, length DIM)."""
    return [round(float(x), 6) for x in feature_vector(track)]


class StoreSimilarity:
    """similarity(a, b) from embeddings stored in the Store (pgvector `<=>` on PostgreSQL, Python cosine
    on SQLite). Falls back to the metadata `similarity` when `a` has no stored embedding. Neighbour
    lists are cached per query track; call `invalidate()` after a library rescan / re-ingest."""

    def __init__(self, store, k: int = 500):
        self.store, self.k = store, k
        self._cache: dict[str, dict[str, float] | None] = {}

    def invalidate(self) -> None:
        self._cache.clear()

    def neighbours(self, track) -> dict[str, float] | None:
        key = str(getattr(track, "path", track))
        if key not in self._cache:
            try:
                got = self.store.similar_tracks(key, k=self.k, active_only=False)
                self._cache[key] = dict(got) if got or self.store.embedding(key) is not None else None
            except (KeyError, LookupError):
                self._cache[key] = None
        return self._cache[key]

    def __call__(self, a, b) -> float:
        n = self.neighbours(a)
        if n is None:
            return similarity(a, b)
        return float(n.get(str(getattr(b, "path", b)), 0.0))

    def similar(self, track, k: int = 5) -> list[tuple[str, float]]:
        """Top-k (path, score) from the store; [] when the track has no stored embedding."""
        n = self.neighbours(track) or {}
        return sorted(n.items(), key=lambda kv: -kv[1])[:k]
