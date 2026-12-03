"""Example RAG store setup."""
from __future__ import annotations

from agentic_framework import GenericVectorStore


def build_knowledge_base() -> GenericVectorStore:
    store = GenericVectorStore()
    store.add("getting_started", "Replace these starter documents with domain knowledge.")
    return store
