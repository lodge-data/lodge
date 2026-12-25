"""``document.vectors`` — per-document chunk-embedding @asset.

Per-document chunk embeddings, partitioned by Document UUID. The
asset depends on ``document.chunks``: when both are scheduled the
DAG runs chunks first so the vectors compute reads the
freshly-rematerialized chunk rows.

Compute contract:

- ``context.partition_key`` MUST be a Document UUID. The asset is
  partition-required (no global "embed everything" semantic).
- Reads current ``DocumentChunk`` rows (after the chunks asset
  rematerializes),
  embeds each chunk's content via the configured
  ``EmbeddingProvider``, replaces the document's vectors in the
  ``VectorStore`` via wipe-by-metadata + upsert.
- Returns ``{document_id, vector_count, embedding_model}`` for
  per-asset run-result observability.

Two-domain transaction note:

The asset reads ``DocumentChunk`` rows from the SQL session and
writes the ``VectorStore`` (separate asyncpg pool, commits
independently). Its SQL writes are the document's status and, for
a document with a stored original but no chunk rows, the chunks it
re-derives from that original (``_rechunk_from_original``); both
roll back with the run's SAVEPOINT if vector writes fail.

Bootstrap orphan situation:

Vectors written by the legacy imperative path
(``IngestionPipeline``) carry metadata
``{filename, project_id, chunk_index}`` — no ``document_id`` key.
The asset writes ``document_id`` into metadata going forward and
uses ``delete_by_metadata({"document_id": ...})`` for wipe. A
document that gets rematerialized via the asset for the first
time will leave its imperative-era vectors orphaned in pgvector
(the chunk UUIDs the orphans key on are gone after the
``document.chunks`` rematerialize). The orphan set is bounded
(one round per pre-asset document) and resolved by the
imperative-path cutover + reindex.

Async-from-sync bridge:

The asset compute is sync (the asset_graph runner gives a sync
``RunContext``). The ``EmbeddingProvider`` + ``VectorStore`` APIs
are async. The compute runs them on the actor thread's persistent
worker loop so the shared, budgeted vector pool never crosses loops.
"""

from __future__ import annotations

import asyncio
import logging
import threading
import uuid
from typing import Any, Awaitable, Optional, TypeVar

from sqlmodel import col, select

from backend.config import settings
from backend.core.embeddings.base import EmbeddingProvider
from backend.core.embeddings.tenant_routing import TenantRoutingEmbedder
from backend.core.vectors.base import VectorRecord, VectorStore
from backend.core.vectors.collections import DOCUMENT_VECTOR_COLLECTION, document_vector_store
from backend.models.documents.documents import Document, DocumentChunk
from backend.models.projects.projects import get_project_tenant_id
from backend.modules.asset_graph import asset
from backend.modules.asset_graph.assets.document_chunk_sources import SOURCE_BLOB
from backend.modules.asset_graph.assets.document_chunks import (
    DOCUMENTS_PARTITION_SPEC,
    materialize_document_chunks,
)
from backend.modules.asset_graph.assets.document_vector_queue import (
    NO_CHUNKS_ERROR,
    PENDING_EMBEDDING,
    SKIPPED_PERMANENT,
)
from backend.modules.asset_graph.runtime.runner import RunContext

logger = logging.getLogger(__name__)

T = TypeVar("T")

# The embedder stays thread-local because its HTTP client is loop-bound. The
# loop and vector store themselves come from ``backend.workers.runtime`` so
# every worker-side vector pool has one owner and one capacity accounting path.
_loop_local = threading.local()


def _get_loop() -> asyncio.AbstractEventLoop:
    # Asset materializations execute in worker actor threads. Use the worker's
    # canonical loop so their asyncpg pool is both loop-safe and included in
    # the fail-closed worker connection budget.
    from backend.workers.runtime import get_loop

    return get_loop()


def _run_sync(coro: Awaitable[T]) -> T:
    """Bridge: run an async coroutine on this thread's persistent
    event loop. Replaces ``asyncio.run`` everywhere in this module
    so the VectorStore's pool stays bound to one loop for the
    thread's lifetime."""
    return _get_loop().run_until_complete(coro)


class DocumentVectorsError(Exception):
    """Raised when the document.vectors compute fn can't proceed —
    missing partition key, document not found, embedding provider
    error. Distinct exception class so per-asset handlers can
    decide retry vs skip semantics."""


# ---------------------------------------------------------------------
# Embedder + vector-store dependency injection.
#
# The asset compute is a free function with no constructor; tests
# need a way to swap the OpenAI client + pgvector pool for fakes.
# Module-level slots + getter pattern matches ``backend/workers/ingest.py``
# (the imperative caller's lazy singleton). Tests assign to
# ``_embedder``/``_vector_store`` directly OR monkeypatch the
# getters; the getters initialize lazily on first production call.
# ---------------------------------------------------------------------

# Thread-local embedder state is implicitly bound to the worker loop first
# awaiting it. If cached process-globally, thread A would bind it to loop A and
# thread B would trip "Future attached to a different loop" on first use.
# Test slots ``_embedder`` / ``_vector_store`` are kept as module-level
# fallbacks so existing tests that assign to them directly keep working.
_embedder: Optional[EmbeddingProvider] = None
_vector_store: Optional[VectorStore] = None


def _get_embedder() -> EmbeddingProvider:
    """Return the per-thread embedder, lazy-initialised on first call.

    Tests may pre-set the module-level ``_embedder`` slot to inject a
    fake; that path stays process-global because tests run on the main
    thread and never trip the multi-loop hazard.
    """
    if _embedder is not None:
        return _embedder
    cached = getattr(_loop_local, "embedder", None)
    if cached is not None:
        return cached
    # Shared by every tenant's jobs on this loop, so it must not capture the
    # first job's tenant; it resolves each job's search model per call.
    cached = TenantRoutingEmbedder()
    _loop_local.embedder = cached
    return cached


def _get_vector_store() -> VectorStore:
    """Return the worker thread's budgeted, loop-owned vector store.

    Tests may pre-set the module-level ``_vector_store`` slot to inject
    an in-memory fake; that path stays process-global for the same
    reason as ``_get_embedder``.
    """
    if _vector_store is not None:
        return _vector_store
    from backend.workers.runtime import get_vector_store

    return get_vector_store()


def _get_embedder_model_name() -> str:
    return str(getattr(_get_embedder(), "_model", settings.openai_embedding_model))


def _document_chunks(session: Any, document_id: uuid.UUID) -> list[DocumentChunk]:
    """Fetch all DocumentChunk rows for a document in chunk_index
    order. Returns the SQLModel rows so callers can read both
    ``id`` (vector key) and ``content`` (embed input) without a
    second query."""
    stmt = (
        select(DocumentChunk)
        .where(col(DocumentChunk.document_id) == document_id)
        .order_by(col(DocumentChunk.chunk_index).asc())
    )
    return list(session.execute(stmt).scalars().all())


async def _rematerialize_vectors(
    embedder: EmbeddingProvider,
    vector_store: VectorStore,
    document_id: uuid.UUID,
    project_id: uuid.UUID,
    tenant_id: Optional[uuid.UUID],
    filename: str,
    chunks: list[DocumentChunk],
) -> int:
    """Async helper: embed + wipe-old + upsert-new. Pulled out of
    the sync compute so the persistent-loop bridge has a single
    awaitable rather than juggling each operation separately."""
    # Ensure collection exists (idempotent — same as the imperative
    # path's ``ensure_collection`` call at pipeline boot).
    await vector_store.ensure_collection(DOCUMENT_VECTOR_COLLECTION, embedder.dimension())

    texts = [chunk.content for chunk in chunks]
    embeddings = await embedder.embed_texts(texts)
    if len(embeddings) != len(chunks):
        # Defensive: every embedding provider should round-trip
        # input length → output length, but a misconfigured/fake
        # provider could break the invariant + cause silent zip
        # mismatch on the upsert below.
        raise DocumentVectorsError(
            f"embedder returned {len(embeddings)} vectors for {len(chunks)} chunks — "
            "length mismatch, refusing to upsert."
        )

    metadata_base: dict = {
        "project_id": str(project_id),
        "filename": filename,
    }
    if tenant_id is not None:
        metadata_base["tenant_id"] = str(tenant_id)
    records = [
        VectorRecord(
            id=str(chunk.id),
            embedding=embedding,
            metadata={
                **(chunk.metadata_json or {}),
                **metadata_base,
                "document_id": str(document_id),
                "chunk_index": chunk.chunk_index,
            },
            content=chunk.content,
        )
        for chunk, embedding in zip(chunks, embeddings)
    ]

    # Wipe before upsert. delete_by_metadata refuses an empty filter,
    # so passing document_id alone is safe even if the metadata key
    # gets renamed in a future schema change (validate_identifier
    # would catch that at the helper boundary).
    await vector_store.delete_by_metadata({"document_id": str(document_id)})
    return await vector_store.upsert(records)


def _rechunk_from_original(context: RunContext, document_id: uuid.UUID) -> list[DocumentChunk]:
    """Chunk a document whose chunk rows are missing but whose original is stored
    (the retry drain rolls a failed run back whole, chunks included), rather than
    conclude it has nothing to index. An unreadable original fails the run."""
    result = materialize_document_chunks(context=context)
    if result["source"] != SOURCE_BLOB:
        raise DocumentVectorsError(
            f"Document {document_id} has no chunks and its stored original could not "
            "be read; it will be retried rather than marked as having nothing to index."
        )
    logger.info(
        "document.vectors: rechunked document_id=%s from its original (chunk_count=%d)",
        document_id,
        result["chunk_count"],
    )
    return _document_chunks(context.session, document_id)


_ASSET_REGISTRATION_KWARGS: dict[str, Any] = {
    "key": "document.vectors",
    "description": (
        "Per-document chunk embeddings. Reads current chunks, "
        "re-embeds via the configured provider, wipe-and-replaces "
        "the document's vectors in pgvector."
    ),
    "group": "ingestion",
    "deps": frozenset({"document.chunks"}),
    "partitions": DOCUMENTS_PARTITION_SPEC,
}


def materialize_document_vectors(*, context: RunContext) -> dict:
    """Re-embed one document's chunks with the current embedder
    config and replace its vectors atomically (within pgvector's
    own tx).

    Convergent rather than idempotent: chunk row UUIDs change
    every time ``document.chunks`` rematerializes (per the chunks
    asset contract),
    so vector IDs change too — the *content* of the vectors is
    deterministic given fixed input + embedder, but the ID set
    rotates each rematerialize. ``delete_by_metadata`` handles the
    rotation cleanly.
    """
    if not context.partition_key:
        raise DocumentVectorsError(
            "document.vectors requires a partition_key (document UUID); "
            "got None. Invoke via per-partition dispatch."
        )

    try:
        document_id = uuid.UUID(context.partition_key)
    except (ValueError, AttributeError) as exc:
        raise DocumentVectorsError(
            f"document.vectors partition_key {context.partition_key!r} is not a valid UUID."
        ) from exc

    session = context.session
    document = session.get(Document, document_id)
    if document is None:
        raise DocumentVectorsError(
            f"Document {document_id} not found — partition key references "
            "a deleted or never-existing row."
        )
    if document.project_id is None:
        # Project FK is nullable in the model but every legitimate
        # ingestion path stamps it; a NULL here means a deleted
        # project that left its document orphaned. Embedding such
        # a document is meaningless (the project_id is part of
        # vector metadata for permission-aware retrieval), so fail
        # loudly rather than write project_id=None into the index.
        raise DocumentVectorsError(
            f"Document {document_id} has no project_id — cannot index. "
            "Likely a stale row whose project was deleted."
        )

    embedder = _get_embedder()
    dimension = _run_sync(embedder.available_dimension())
    if dimension is None:
        # No search model for this tenant yet. The document keeps its chunks
        # and stays pending_embedding; the pending-embedding sweep queues it
        # again once a model is connected. Not a failure, so nothing retries.
        document.processing_status = PENDING_EMBEDDING
        session.add(document)
        logger.info("document.vectors: no search model yet for document_id=%s", document_id)
        return _result(document_id, vector_count=0)
    chunks = _document_chunks(session, document_id)
    if not chunks and document.original_blob_key:
        chunks = _rechunk_from_original(context, document_id)
    vector_store = document_vector_store(_get_vector_store(), dimension)

    if not chunks:
        # The document's source yields no chunks (no stored original and no
        # chunk text, or the original chunks to nothing). Wipe any remaining
        # vectors for this doc and report zero.
        deleted = _run_sync(vector_store.delete_by_metadata({"document_id": str(document_id)}))
        document.processing_status = SKIPPED_PERMANENT
        document.processing_error = NO_CHUNKS_ERROR
        document.chunk_count = 0
        session.add(document)
        logger.info(
            "document.vectors: no chunks for document_id=%s, wiped %d residual vectors",
            document_id,
            deleted,
        )
        return _result(document_id, vector_count=0)

    # CR/LF strip on filename so an operator-poisoned title /
    # source_path can't inject synthetic structured-log records via
    # the asset's INFO line below. Same hardening as the chunks
    # asset's chunk_label.
    raw_filename = document.title or document.source_path or f"document-{document_id}"
    safe_filename = raw_filename.replace("\n", " ").replace("\r", " ")

    project_tenant_id = get_project_tenant_id(session, document.project_id)

    upserted = _run_sync(
        _rematerialize_vectors(
            embedder=embedder,
            vector_store=vector_store,
            document_id=document_id,
            project_id=document.project_id,
            tenant_id=project_tenant_id,
            filename=safe_filename,
            chunks=chunks,
        )
    )

    logger.info(
        "document.vectors rematerialized: document_id=%s vector_count=%d model=%s",
        document_id,
        upserted,
        _get_embedder_model_name(),
    )
    document.processing_status = "complete"
    document.processing_error = None
    document.chunk_count = len(chunks)
    session.add(document)
    return _result(document_id, vector_count=upserted)


def _result(document_id: uuid.UUID, vector_count: int) -> dict:
    """Build the canonical run-result dict. Pulled out so future
    additions (e.g. ``embedding_model_version``, ``elapsed_ms``)
    land in one place rather than being missed in one of the two
    return sites."""
    return {
        "document_id": str(document_id),
        "vector_count": vector_count,
        "embedding_model": _get_embedder_model_name(),
    }


def register_document_vectors_asset() -> None:
    """Apply the ``@asset`` decorator with the canonical kwargs.
    Called once at module import (below); test fixtures call this
    again after ``_clear_registry()``. Single source of truth so
    test args can't drift from production registration."""
    asset(**_ASSET_REGISTRATION_KWARGS)(materialize_document_vectors)


# Production-time registration. Tests that wipe the registry
# call ``register_document_vectors_asset()`` from their fixture.
register_document_vectors_asset()


__all__ = [
    "DocumentVectorsError",
    "materialize_document_vectors",
    "register_document_vectors_asset",
]
