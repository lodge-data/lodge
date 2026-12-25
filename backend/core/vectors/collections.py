"""Shared pgvector collection names."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from backend.core.vectors.base import VectorStore

DOCUMENT_VECTOR_COLLECTION = "document_embeddings"
DOCUMENT_WORKSPACE_VECTOR_COLLECTION = "document_workspace_embeddings"
# Renamed from "entity_embeddings": migration 0299 owns that table name for
# the learned entity-resolution embedding store, and the two schemas are
# incompatible (the collision made runtime entity vector search no-op
# wherever 0299 had created its table first). Migration 0314 renames any
# existing collection-shaped table.
ENTITY_VECTOR_COLLECTION = "entity_profile_vectors"


def document_vector_store(vectors: VectorStore, dimension: int) -> VectorStore:
    """The document chunk collection at ``dimension`` on a collection-aware store.

    pgvector keeps one table per collection and dimension; a store without
    collections (tests, single-table backends) is returned as is.
    """
    collection = getattr(vectors, "collection", None)
    if callable(collection):
        return collection(DOCUMENT_VECTOR_COLLECTION, dimension)
    return vectors
