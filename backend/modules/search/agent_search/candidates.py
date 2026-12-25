"""Hybrid candidate generation for agent search.

Three independent sources, each returning its own best-first ranking; the
engine fuses them with Reciprocal Rank Fusion (ranking.rrf_fuse):

- ``vector``      pgvector semantic search over document chunks, document
                  workspaces, and entity profiles (requires an embedder).
- ``opensearch``  the catalog full-text index when deployed; silently
                  contributes nothing when disabled or unreachable.
- ``name_match``  Postgres ILIKE over asset names/aliases/titles for every
                  gallery-visible kind — the zero-dependency lexical floor
                  that always works (``agent_search.lexical``).
- ``content_match`` Postgres ILIKE over descriptions, document chunk text,
                  report bodies and table column descriptors; emitted by the same lexical floor
                  pass as ``name_match``.

Every source is tenant/project fail-closed: vector search inherits the
store's mandatory scoping, OpenSearch filters through accessible projects,
and the lexical floor filters ``project_id`` in SQL.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from dataclasses import dataclass
from dataclasses import field as dataclass_field
from typing import Any, Mapping

from sqlmodel import Session

from backend.core.embeddings.base import EmbeddingProvider
from backend.core.vectors.base import VectorStore
from backend.core.vectors.collections import (
    DOCUMENT_VECTOR_COLLECTION,
    DOCUMENT_WORKSPACE_VECTOR_COLLECTION,
    ENTITY_VECTOR_COLLECTION,
)
from backend.modules.assets import AssetKind
from backend.modules.search.agent_search.lexical import name_match_candidates
from backend.modules.search.agent_search.ranking import AssetKey

logger = logging.getLogger(__name__)

_PER_COLLECTION_K = 30


@dataclass
class CandidatePool:
    """Per-source rankings plus locator hints carried by the hits."""

    rank_lists: dict[str, list[AssetKey]] = dataclass_field(default_factory=dict)
    locator_hints: dict[AssetKey, Mapping[str, Any]] = dataclass_field(default_factory=dict)

    @property
    def keys(self) -> set[AssetKey]:
        return {key for ranked in self.rank_lists.values() for key in ranked}

    def source_counts(self) -> dict[str, int]:
        return {name: len(ranked) for name, ranked in self.rank_lists.items()}


def gather_candidates(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    user_id: uuid.UUID,
    is_admin: bool,
    query: str,
    query_toks: tuple[str, ...],
    embedder: EmbeddingProvider | None,
    vectors: VectorStore | None,
    include_vector: bool = True,
    include_opensearch: bool = True,
    include_name_match: bool = True,
    vector_results: list[tuple[str, list[Any]]] | None = None,
) -> CandidatePool:
    pool = CandidatePool()
    if vector_results is not None:
        _rank_vector_results(pool, vector_results)
    elif include_vector and embedder is not None and vectors is not None:
        _vector_candidates(
            pool,
            embedder=embedder,
            vectors=vectors,
            project_id=project_id,
            tenant_id=tenant_id,
            query=query,
        )
    if include_opensearch:
        _opensearch_candidates(
            pool,
            session,
            project_id=project_id,
            tenant_id=tenant_id,
            user_id=user_id,
            is_admin=is_admin,
            query=query,
        )
    if include_name_match:
        name_match_candidates(
            pool, session, project_id=project_id, query_toks=query_toks
        )
    return pool


async def fetch_vector_candidates(
    *,
    embedder: EmbeddingProvider,
    vectors: VectorStore,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    query: str,
) -> list[tuple[str, list[Any]]]:
    """Run the per-collection vector searches on the CALLER's event loop.

    The shared PgVectorStore pool is bound to the loop that first awaited
    it; running these searches from a different loop (e.g. asyncio.run in
    a worker thread) corrupts in-flight connections and surfaces as
    "another operation is in progress" on unrelated queries. Async hosts
    must await this first and pass the results into the engine.
    """
    # Per-collection search is a PgVectorStore capability, not part of the
    # abstract VectorStore contract; a store without it has no multi-
    # collection layout to search.
    search_in_collection = getattr(vectors, "search_in_collection", None)
    if search_in_collection is None:
        logger.debug("vector store has no per-collection search; skipping vector candidates")
        return []
    query_vector = await embedder.embed_query(query)
    filter_metadata = {"project_id": str(project_id)}

    async def _search(collection: str) -> tuple[str, list[Any]]:
        try:
            await vectors.ensure_collection(collection, embedder.dimension())
            results = await search_in_collection(
                collection,
                query_vector,
                top_k=_PER_COLLECTION_K,
                filter_metadata=dict(filter_metadata),
                tenant_id=tenant_id,
            )
        except Exception as exc:  # noqa: BLE001 - a missing collection must not kill search
            logger.debug("vector search skipped for %s: %s", collection, exc)
            return collection, []
        return collection, results

    return list(
        await asyncio.gather(
            _search(DOCUMENT_VECTOR_COLLECTION),
            _search(DOCUMENT_WORKSPACE_VECTOR_COLLECTION),
            _search(ENTITY_VECTOR_COLLECTION),
        )
    )


def _vector_candidates(
    pool: CandidatePool,
    *,
    embedder: EmbeddingProvider,
    vectors: VectorStore,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    query: str,
) -> None:
    """Sync fallback for callers with no running event loop (benchmark
    scripts that own their store). Async hosts must use
    fetch_vector_candidates instead — see its docstring."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        pass
    else:
        raise RuntimeError(
            "vector candidates must not run from a running event loop: "
            "await fetch_vector_candidates() and pass vector_results instead"
        )
    try:
        collections = asyncio.run(
            fetch_vector_candidates(
                embedder=embedder,
                vectors=vectors,
                project_id=project_id,
                tenant_id=tenant_id,
                query=query,
            )
        )
    except Exception as exc:  # noqa: BLE001 - embed failure degrades, not fails
        logger.warning("vector candidate generation failed: %s", exc)
        return
    _rank_vector_results(pool, collections)


def _rank_vector_results(
    pool: CandidatePool, collections: list[tuple[str, list[Any]]]
) -> None:
    ranked: list[AssetKey] = []
    seen: set[AssetKey] = set()
    merged: list[tuple[float, AssetKey, Mapping[str, Any] | None]] = []
    for collection, results in collections:
        for result in results:
            key, locator = _vector_hit_key(collection, result)
            if key is None:
                continue
            merged.append((float(result.score), key, locator))
    merged.sort(key=lambda item: item[0], reverse=True)
    for score, key, locator in merged:
        if key in seen:
            continue
        seen.add(key)
        ranked.append(key)
        if locator is not None and key not in pool.locator_hints:
            pool.locator_hints[key] = locator
    if ranked:
        pool.rank_lists["vector"] = ranked


def _vector_hit_key(
    collection: str, result: Any
) -> tuple[AssetKey | None, Mapping[str, Any] | None]:
    metadata = getattr(result, "metadata", None) or {}
    try:
        if collection == DOCUMENT_VECTOR_COLLECTION:
            document_id = metadata.get("document_id")
            if not document_id:
                return None, None
            locator = None
            if metadata.get("chunk_index") is not None:
                locator = {"chunk_index": int(metadata["chunk_index"])}
            return (AssetKind.DOCUMENT.value, uuid.UUID(str(document_id))), locator
        if collection == DOCUMENT_WORKSPACE_VECTOR_COLLECTION:
            workspace_id = metadata.get("workspace_id")
            if not workspace_id:
                return None, None
            locator = None
            if metadata.get("chunk_index") is not None:
                locator = {"chunk_index": int(metadata["chunk_index"])}
            return (
                (AssetKind.DOCUMENT_WORKSPACE.value, uuid.UUID(str(workspace_id))),
                locator,
            )
        if collection == ENTITY_VECTOR_COLLECTION:
            return (AssetKind.ENTITY.value, uuid.UUID(str(result.id))), None
    except (TypeError, ValueError):
        return None, None
    return None, None


def _opensearch_candidates(
    pool: CandidatePool,
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    user_id: uuid.UUID,
    is_admin: bool,
    query: str,
) -> None:
    from backend.modules.search.service import SearchFilters
    from backend.modules.search.service import query as catalog_query

    try:
        result = catalog_query(
            session,
            q=query,
            user_id=user_id,
            is_admin=is_admin,
            filters=SearchFilters(project_ids=(str(project_id),)),
            size=_PER_COLLECTION_K,
            tenant_id=tenant_id,
        )
    except Exception as exc:  # noqa: BLE001 - the catalog index is optional
        logger.debug("opensearch candidates skipped: %s", exc)
        return
    ranked: list[AssetKey] = []
    for hit in result.hits:
        try:
            ranked.append((hit.kind, uuid.UUID(hit.id)))
        except (TypeError, ValueError):
            continue
    if ranked:
        pool.rank_lists["opensearch"] = ranked
