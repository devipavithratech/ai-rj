"""Compatibility imports for the reusable RAG store."""
try:
    from ...agentic_framework.rag import GenericVectorStore, KnowledgeDoc, tokenize
except ImportError:
    from agentic_framework.rag import GenericVectorStore, KnowledgeDoc, tokenize

__all__ = ["GenericVectorStore", "KnowledgeDoc", "tokenize"]
