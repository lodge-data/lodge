"""Document workspace indexing — chunks + embeds materialized_text into
pgvector and refreshes the OpenSearch ``body_text`` field.

Design constraints (from the user discussion that scoped this work):

- **Replace, never append.** Each workspace has at most ONE set of chunks
  in the vector store at any time. When the live ``materialized_text``
  changes, the worker deletes the previous chunks for that workspace and
  writes a fresh set. This is what keeps the vector DB clean across
  iterative editing — 100 saves still leaves one set of chunks per
  workspace, not 100 sets.

- **Snapshots are NOT indexed.** Asset-version rows are saved as JSON
  history in ``asset_versions`` but never enter pgvector. Searching
  always returns the latest content; old versions stay reachable by
  ``version_id`` through version-read endpoints.

- **Hash-skip on unchanged.** ``DocumentWorkspace.materialized_text_indexed_hash``
  stores the SHA-256 of the text the worker last embedded. If a fresh
  hash matches, we skip the chunk + embed work entirely. That makes
  2-minute CDC reindex affordable when the user is hitting Cmd-S
  100 times in five minutes — the worker only re-embeds when the text
  actually changed.

- **Fail-open per-workspace.** Per-row exceptions are caught and logged;
  one bad workspace can't poison the batch.

The indexer pipeline is intentionally narrow: ``materialized_text`` →
core workspace-text partitioner → embed batch → upsert. We do not
parse the legacy BlockNote JSON here — markdown/plain text is the
canonical search target for both lexical (OpenSearch ``body_text``)
and semantic (pgvector) retrieval.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlmodel import Session, col, select

from backend.core.embeddings.base import EmbeddingProvider
from backend.core.ingestion.workspace_text_partition import partition_workspace_text
from backend.core.vectors.base import VectorRecord, VectorStore
from backend.core.vectors.collections import DOCUMENT_WORKSPACE_VECTOR_COLLECTION
from backend.models.documents.workspaces import DocumentWorkspace
from backend.models.events.domain_events import DomainEvent
from backend.modules.assets import AssetKind

logger = logging.getLogger(__name__)


# Vector-store collection name for workspace embeddings. Distinct from
# ``document_embeddings`` (immutable corpus) so we can ``ensure_collection``
# with the embedding model's current dimension without disturbing other
# stores. Reserved future use: a workspace publication adapter
# could write into a third collection ``published_dataset_embeddings``.
_COLLECTION_NAME = DOCUMENT_WORKSPACE_VECTOR_COLLECTION


@dataclass
class ReindexResult:
    """Per-batch summary suitable for log lines + metrics."""

    considered: int = 0
    reindexed: int = 0
    skipped_unchanged: int = 0
    deleted_empty: int = 0
    failed: int = 0
    failed_ids: list[uuid.UUID] = field(default_factory=list)


def _hash_text(text: str) -> str:
    """SHA-256 hex of the raw text. Used as the skip-on-unchanged signal."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _chunk_metadata(
    workspace: DocumentWorkspace,
    chunk_index: int,
) -> dict:
    """Vector-record metadata. Used both for filter-by-workspace
    deletes and for per-chunk attribution in agent retrieval."""
    return {
        "asset_kind": AssetKind.DOCUMENT_WORKSPACE.value,
        "workspace_id": str(workspace.id),
        "project_id": str(workspace.project_id) if workspace.project_id else None,
        "tenant_id": str(workspace.tenant_id) if workspace.tenant_id else None,
        "chunk_index": chunk_index,
        "name": workspace.name,
    }


def _record_id(workspace_id: uuid.UUID, chunk_index: int) -> str:
    """Deterministic vector-record id. Lets us upsert without an
    explicit delete pass — the (workspace, chunk_index) pair is unique."""
    return f"{workspace_id}:{chunk_index}"


def _workspace_vector_store(
    vectors: VectorStore,
    embedder: EmbeddingProvider,
) -> VectorStore:
    collection = getattr(vectors, "collection", None)
    if callable(collection):
        return collection(_COLLECTION_NAME, embedder.dimension())
    return vectors


async def reindex_workspace(
    session: Session,
    embedder: EmbeddingProvider,
    vectors: VectorStore,
    workspace: DocumentWorkspace,
) -> str:
    """Re-embed one workspace if the materialized_text has changed.

    Returns one of ``"reindexed"`` / ``"skipped"`` / ``"deleted_empty"``.
    Caller commits the session to persist the new hash.

    Empty text → delete any stale chunks (the user cleared the doc).
    Hash unchanged → skip (no-op).
    Otherwise → chunk, embed batch, upsert, stamp new hash.
    """
    text = workspace.materialized_text or ""
    new_hash = _hash_text(text) if text.strip() else ""

    if not text.strip():
        # Clear vector chunks for the workspace; no embedding work.
        if workspace.materialized_text_indexed_hash:
            await vectors.delete_by_metadata({"workspace_id": str(workspace.id)})
            workspace.materialized_text_indexed_hash = None
            session.add(workspace)
        return "deleted_empty"

    if workspace.materialized_text_indexed_hash == new_hash:
        return "skipped"

    partitioned = partition_workspace_text(text, workspace.name or str(workspace.id))
    chunks = partitioned.chunks
    if not chunks:
        # Defensive — text.strip() said non-empty but chunker dropped
        # everything. Treat as empty so we converge.
        await vectors.delete_by_metadata({"workspace_id": str(workspace.id)})
        workspace.materialized_text_indexed_hash = None
        session.add(workspace)
        return "deleted_empty"

    # Drop previous chunks for this workspace before upserting fresh
    # ones. Replace-not-append: even if the new chunk count is lower
    # than the old one, no stale chunks linger.
    await vectors.delete_by_metadata({"workspace_id": str(workspace.id)})

    embeddings = await embedder.embed_texts([chunk.text for chunk in chunks])
    if len(embeddings) != len(chunks):
        raise ValueError(
            f"embedder returned {len(embeddings)} vectors for {len(chunks)} workspace chunks"
        )
    records = [
        VectorRecord(
            id=_record_id(workspace.id, chunk.index),
            embedding=vec,
            metadata={
                **(chunk.metadata_json or {}),
                **_chunk_metadata(workspace, chunk.index),
            },
            content=chunk.text,
        )
        for chunk, vec in zip(chunks, embeddings)
    ]
    await vectors.upsert(records)

    workspace.materialized_text_indexed_hash = new_hash
    session.add(workspace)
    return "reindexed"


def dispatch_recent_workspace_events(
    session: Session,
    embedder: Optional[EmbeddingProvider],
    vectors: Optional[VectorStore],
    *,
    lookback: timedelta = timedelta(minutes=5),
    cap: int = 100,
) -> ReindexResult:
    """CDC sweep: walk recent ``domain_events`` for workspace updates,
    dedup by workspace id, and reindex each one once.

    No-ops cleanly when either ``embedder`` or ``vectors`` is None
    (operator hasn't configured embeddings, or pgvector is offline).
    Returns a summary suitable for log lines.

    Owns the session's commit semantics: one commit at the end on
    success, rollback + re-raise on any unexpected exception. Per-
    workspace failures are caught and counted in ``failed`` /
    ``failed_ids`` without aborting the batch.

    Note: the lookback window deliberately overlaps with the cron
    interval (default 5min lookback for a 2min cron). That redundancy
    is fine because the hash-skip path makes re-runs free, and it
    closes the window where a worker crash + restart could miss an
    event that fired during the gap.
    """
    result = ReindexResult()
    if embedder is None or vectors is None:
        return result
    vectors = _workspace_vector_store(vectors, embedder)

    cutoff = datetime.now(timezone.utc) - lookback
    rows = session.scalars(
        select(DomainEvent)
        .where(
            DomainEvent.asset_kind == AssetKind.DOCUMENT_WORKSPACE.value,
            DomainEvent.emitted_at >= cutoff,
        )
        .order_by(col(DomainEvent.emitted_at).asc())
        .limit(5000)
    ).all()

    seen: set[uuid.UUID] = set()
    workspace_ids: list[uuid.UUID] = []
    for event in rows:
        if event.asset_id is None or event.asset_id in seen:
            continue
        seen.add(event.asset_id)
        workspace_ids.append(event.asset_id)
        if len(workspace_ids) >= cap:
            break

    result.considered = len(workspace_ids)

    if not workspace_ids:
        return result

    workspaces = session.scalars(
        select(DocumentWorkspace).where(col(DocumentWorkspace.id).in_(workspace_ids))
    ).all()

    # Resolve embed/vector calls with a fresh event loop. The scheduler
    # invokes us synchronously from a worker thread; the embedder /
    # vector-store SDKs are async-only.
    try:
        loop = asyncio.new_event_loop()
        try:
            for workspace in workspaces:
                try:
                    outcome = loop.run_until_complete(
                        reindex_workspace(session, embedder, vectors, workspace)
                    )
                    if outcome == "reindexed":
                        result.reindexed += 1
                    elif outcome == "skipped":
                        result.skipped_unchanged += 1
                    elif outcome == "deleted_empty":
                        result.deleted_empty += 1
                except Exception:
                    logger.exception(
                        "Workspace reindex failed: workspace_id=%s",
                        workspace.id,
                    )
                    result.failed += 1
                    result.failed_ids.append(workspace.id)
        finally:
            loop.close()
        session.commit()
    except Exception:
        session.rollback()
        raise

    return result


async def ensure_workspace_collection(
    embedder: EmbeddingProvider,
    vectors: VectorStore,
) -> None:
    """Bootstrap the pgvector collection on first call. Safe to invoke
    repeatedly — ``ensure_collection`` is idempotent."""
    await _workspace_vector_store(vectors, embedder).ensure_collection(
        _COLLECTION_NAME,
        embedder.dimension(),
    )


__all__ = [
    "ReindexResult",
    "dispatch_recent_workspace_events",
    "ensure_workspace_collection",
    "reindex_workspace",
]
