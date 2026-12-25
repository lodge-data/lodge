"""Queue a document's search vectors for the asset-graph worker.

A document whose chunks are written but not yet embedded waits in
``PENDING_EMBEDDING``; ``queue_document_vectors`` asks the worker to embed it
after the caller's transaction commits. A document uploaded while its
organization had no search model also waits there, and
``queue_documents_awaiting_search_model`` queues it once one is connected.
"""

from __future__ import annotations

import logging
import uuid

from sqlalchemy import String, and_, cast, exists, or_
from sqlmodel import Session, col, select

from backend.core.embeddings.tenant_routing import search_model_connected
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.assets.graph_executions import (
    AssetGraphExecution,
    AssetGraphExecutionStatus,
)
from backend.models.documents.documents import Document
from backend.modules.asset_graph.assets.document_chunks import DOCUMENTS_PARTITION_SPEC
from backend.modules.asset_graph.core.dynamic_partitions import add_partition_key
from backend.modules.asset_graph.dispatch.single import enqueue_asset_execution

logger = logging.getLogger(__name__)

#: ``Document.processing_status`` of a document whose chunks wait for vectors.
PENDING_EMBEDDING = "pending_embedding"
#: ``Document.processing_status`` of a document with nothing to index.
SKIPPED_PERMANENT = "skipped_permanent"
#: ``Document.processing_error`` of a document a vectors run found nothing to index in.
NO_CHUNKS_ERROR = "no_chunks"
DOCUMENT_VECTORS_ASSET = "document.vectors"
SEARCH_MODEL_CONNECTED_SOURCE = "search_model_connected"
#: Documents queued per sweep, across every organization.
SWEEP_BATCH = 200


def queue_document_vectors(
    session: Session, document_id: uuid.UUID, *, source: str, tenant_id: uuid.UUID | None
) -> AssetGraphExecution:
    add_partition_key(session, DOCUMENTS_PARTITION_SPEC, str(document_id))
    return enqueue_asset_execution(
        session,
        DOCUMENT_VECTORS_ASSET,
        partition_key=str(document_id),
        source=source,
        tenant_id=tenant_id,
    )


def queue_documents_awaiting_search_model(session: Session) -> dict[str, int]:
    """Queue documents that waited for a search model once their organization has one.

    Scheduled task handler. A document is queued again only when no vectors
    run for it is queued, running or failed: a run that found no search model
    finishes as succeeded and leaves the document waiting, so connecting a
    model later queues it here, while a failed run is left for the operator
    backfill instead of being retried every tick.
    """
    counts = {"organizations_waiting": 0, "queued": 0}
    with tenant_scope(None):
        rows = session.exec(
            select(Document.tenant_id)
            .where(*awaiting_search_model())
            .where(~_vectors_run_unfinished_or_failed())
            .distinct()
            .execution_options(include_all_project_branches=True)
        ).all()
    # A document with no organization has no search model to wait for.
    tenant_ids = [tenant_id for tenant_id in rows if tenant_id is not None]
    session.rollback()
    remaining = SWEEP_BATCH
    for tenant_id in tenant_ids:
        if remaining <= 0:
            break
        with tenant_scope(tenant_id):
            if not search_model_connected(session):
                session.rollback()
                counts["organizations_waiting"] += 1
                continue
            queued = _queue_tenant_documents(session, tenant_id, limit=remaining)
        counts["queued"] += queued
        remaining -= queued
    if counts["queued"]:
        logger.info("Queued %d documents that waited for a search model", counts["queued"])
    return counts


def _queue_tenant_documents(session: Session, tenant_id: uuid.UUID, *, limit: int) -> int:
    rows = session.exec(
        select(Document.id, Document.project_branch_id)
        .where(*awaiting_search_model())
        .where(Document.tenant_id == tenant_id)
        .where(~_vectors_run_unfinished_or_failed())
        .order_by(col(Document.updated_at))
        .limit(limit)
        .execution_options(include_all_project_branches=True)
    ).all()
    try:
        for document_id, project_branch_id in rows:
            with selected_branch_scope(project_branch_id):
                queue_document_vectors(
                    session,
                    document_id,
                    source=SEARCH_MODEL_CONNECTED_SOURCE,
                    tenant_id=tenant_id,
                )
        session.commit()
    except Exception:
        session.rollback()
        logger.exception("Queueing documents that waited for a search model failed")
        return 0
    return len(rows)


def awaiting_search_model() -> tuple:
    """Documents that wait for a search model and that a vectors run can index."""
    return (
        col(Document.processing_status) == PENDING_EMBEDDING,
        col(Document.project_id).is_not(None),
        col(Document.deleted_at).is_(None),
        # The vectors run chunks the stored original, or re-chunks stored text.
        or_(col(Document.original_blob_key).is_not(None), col(Document.chunk_count) > 0),
    )


def vectors_backfill_eligible():
    """Documents the operator vectors backfill queues.

    Those waiting for a search model, and those marked as having no chunks
    while their original is still stored: a vectors run used to conclude that
    when a failed run's chunk rows had been rolled back. The second kind is
    not swept automatically, since an original that really chunks to nothing
    would be queued again on every tick.
    """
    return or_(
        and_(*awaiting_search_model()),
        and_(
            col(Document.processing_status) == SKIPPED_PERMANENT,
            col(Document.processing_error) == NO_CHUNKS_ERROR,
            col(Document.original_blob_key).is_not(None),
            col(Document.project_id).is_not(None),
            col(Document.deleted_at).is_(None),
        ),
    )


def _vectors_run_unfinished_or_failed():
    return exists().where(
        col(AssetGraphExecution.asset_key) == DOCUMENT_VECTORS_ASSET,
        col(AssetGraphExecution.partition_key) == cast(Document.id, String),
        col(AssetGraphExecution.status) != AssetGraphExecutionStatus.SUCCEEDED,
    )


__all__ = [
    "DOCUMENT_VECTORS_ASSET",
    "NO_CHUNKS_ERROR",
    "PENDING_EMBEDDING",
    "SKIPPED_PERMANENT",
    "queue_document_vectors",
    "queue_documents_awaiting_search_model",
    "vectors_backfill_eligible",
]
