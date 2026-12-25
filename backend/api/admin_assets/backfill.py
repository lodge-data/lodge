"""Backfill routes for admin assets."""

from __future__ import annotations

import logging
import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlmodel import col, select

from backend.api.admin_assets.execution_helpers import (
    _cascade_targets,
    _execute_dynamic_backfill,
    _planned_dynamic_backfill,
    _scoped_dynamic_partition_keys,
)
from backend.api.admin_assets.query_helpers import (
    _safe_asset_key_preview,
    _utc_dt,
    _verify_project_scope,
)
from backend.api.admin_assets.schemas import (
    BackfillPlannedPartition,
    BackfillRequest,
    BackfillResponse,
    PartitionRunResultResponse,
)
from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import get_session
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import get_tenant_id
from backend.core.ops.audit_log import record_event
from backend.models.documents.documents import Document
from backend.modules.asset_graph import (
    AssetNotFoundError,
    DynamicPartitionsSpec,
    PartitionSpec,
    all_assets,
    backfill_asset,
    build_graph,
    get_asset,
)
from backend.modules.asset_graph.assets.document_vector_queue import (
    queue_document_vectors,
    vectors_backfill_eligible,
)

router = APIRouter()
logger = logging.getLogger(__name__)


class PendingEmbeddingBackfillRequest(BaseModel):
    dry_run: bool = True
    project_id: uuid.UUID | None = None
    document_ids: list[uuid.UUID] | None = Field(default=None, max_length=200)
    limit: int = Field(default=100, ge=1, le=500)


class PendingEmbeddingBackfillResponse(BaseModel):
    dry_run: bool
    project_id: uuid.UUID | None = None
    planned: list[dict[str, Any]]
    total: int
    succeeded: int = 0
    failed: int = 0
    results: list[dict[str, Any]] = Field(default_factory=list)


@router.post(
    "/assets/documents/pending-embedding/backfill",
    response_model=PendingEmbeddingBackfillResponse,
    status_code=status.HTTP_200_OK,
)
def backfill_pending_embedding_documents(
    body: PendingEmbeddingBackfillRequest,
    admin: AuthUser = Depends(
        require_tenant_capability("tenant.asset.manage", read_tenant_records=True)
    ),
) -> PendingEmbeddingBackfillResponse:
    """Queue vectors for the documents ``vectors_backfill_eligible`` selects."""

    tenant_id = get_tenant_id()
    with get_session() as session:
        _verify_project_scope(session, project_id=body.project_id, tenant_id=tenant_id)
        stmt = (
            select(Document)
            .where(Document.tenant_id == tenant_id)
            .where(vectors_backfill_eligible())
            .order_by(col(Document.updated_at).asc())
            .limit(body.limit)
        )
        if body.project_id is not None:
            stmt = stmt.where(Document.project_id == body.project_id)
        if body.document_ids is not None:
            stmt = stmt.where(col(Document.id).in_(body.document_ids))
        docs = list(session.exec(stmt).all())
        planned = [
            {
                "document_id": str(doc.id),
                "project_id": str(doc.project_id) if doc.project_id else None,
                "title": doc.title,
                "source_path": doc.source_path,
                "processing_status": doc.processing_status,
                "processing_error": doc.processing_error,
            }
            for doc in docs
        ]
        record_event(
            session=session,
            event_type="admin.documents.pending_embedding.backfill",
            actor=admin,
            outcome="success",
            target_type="document",
            target_id="pending_embedding",
            details={
                "dry_run": body.dry_run,
                "tenant_id": str(tenant_id) if tenant_id else None,
                "project_id": str(body.project_id) if body.project_id else None,
                "planned_count": len(planned),
            },
        )
        if body.dry_run:
            session.commit()
            return PendingEmbeddingBackfillResponse(
                dry_run=True,
                project_id=body.project_id,
                planned=planned,
                total=len(planned),
            )

    results: list[dict[str, Any]] = []
    with get_session() as session:
        planned_ids = [uuid.UUID(item["document_id"]) for item in planned]
        still_eligible = set(
            session.exec(
                select(Document.id)
                .where(col(Document.id).in_(planned_ids))
                .where(Document.tenant_id == tenant_id)
                .where(vectors_backfill_eligible())
            ).all()
        )
        for document_id in planned_ids:
            if document_id not in still_eligible:
                results.append(
                    {
                        "document_id": str(document_id),
                        "status": "skipped",
                        "error": "Document is no longer eligible",
                    }
                )
                continue
            execution = queue_document_vectors(
                session, document_id, source="pending_embedding_backfill", tenant_id=tenant_id
            )
            results.append(
                {
                    "document_id": str(document_id),
                    "status": "queued",
                    "execution_id": str(execution.id),
                    "error": None,
                }
            )
        failed = sum(1 for row in results if row["status"] == "failed")
        succeeded = sum(1 for row in results if row["status"] in {"queued", "skipped"})
        record_event(
            session=session,
            event_type="admin.documents.pending_embedding.backfill",
            actor=admin,
            outcome="success" if failed == 0 else "partial_failure",
            target_type="document",
            target_id="pending_embedding",
            details={
                "dry_run": False,
                "tenant_id": str(tenant_id) if tenant_id else None,
                "project_id": str(body.project_id) if body.project_id else None,
                "planned_count": len(planned),
                "executed_count": len(results),
                "failed": failed,
                "queued": sum(1 for row in results if row["status"] == "queued"),
            },
        )
        session.commit()
    return PendingEmbeddingBackfillResponse(
        dry_run=False,
        project_id=body.project_id,
        planned=planned,
        total=len(results),
        succeeded=succeeded,
        failed=failed,
        results=results,
    )


@router.post(
    "/assets/{asset_key}/backfill",
    response_model=BackfillResponse,
    status_code=status.HTTP_200_OK,
)
def backfill_registered_asset(
    asset_key: str,
    body: BackfillRequest,
    admin: AuthUser = Depends(
        require_tenant_capability("tenant.asset.manage", read_tenant_records=True)
    ),
) -> BackfillResponse:
    """Plan or run a scoped backfill for one registered asset.

    ``dry_run`` defaults to true so operators can inspect the exact
    partition fanout before any compute function mutates storage.
    Dynamic partitions are resolved through their backing asset rows
    and filtered by the active tenant context plus optional
    ``project_id``; explicit partition keys are validated against
    the same scope before execution.
    """
    try:
        defn = get_asset(asset_key)
    except AssetNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"asset {_safe_asset_key_preview(asset_key)!r} not registered",
        ) from exc

    if defn.partitions is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"asset {_safe_asset_key_preview(asset_key)!r} is unpartitioned",
        )

    tenant_id = get_tenant_id()
    with get_session() as session:
        _verify_project_scope(session, project_id=body.project_id, tenant_id=tenant_id)

        try:
            graph = build_graph(all_assets())
        except Exception as exc:
            session.rollback()
            logger.warning(
                "backfill graph build failed for asset_key=%s: %s",
                _safe_asset_key_preview(asset_key),
                exc,
            )
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="asset graph build failed; see worker logs",
            ) from exc

        if isinstance(defn.partitions, DynamicPartitionsSpec):
            keys = _scoped_dynamic_partition_keys(
                session,
                spec=defn.partitions,
                requested=body.partition_keys,
                project_id=body.project_id,
                tenant_id=tenant_id,
                limit=body.limit,
            )
            planned = _planned_dynamic_backfill(
                graph=graph,
                asset_key=asset_key,
                partition_keys_for_run=keys,
                cascade=body.cascade,
            )
            per_partition: list[PartitionRunResultResponse] = []
            if not body.dry_run:
                try:
                    per_partition = _execute_dynamic_backfill(
                        session,
                        graph=graph,
                        asset_key=asset_key,
                        partition_keys_for_run=keys,
                        cascade=body.cascade,
                        tenant_id=tenant_id,
                    )
                except Exception:
                    session.rollback()
                    raise

            failed = sum(1 for row in per_partition if row.status == "failed")
            succeeded = sum(1 for row in per_partition if row.status == "success")
            queued = sum(1 for row in per_partition if row.status == "queued")
            outcome = "success" if body.dry_run or failed == 0 else "partial_failure"
            record_event(
                session=session,
                event_type="admin.asset.backfill",
                actor=admin,
                outcome=outcome,
                target_type="asset",
                target_id=asset_key,
                details={
                    "dry_run": body.dry_run,
                    "cascade": body.cascade,
                    "tenant_id": str(tenant_id) if tenant_id else None,
                    "project_id": str(body.project_id) if body.project_id else None,
                    "partition_kind": "dynamic",
                    "partition_dimension": defn.partitions.name,
                    "planned_count": len(planned),
                    "executed_count": len(per_partition),
                    "queued": queued,
                    "failed": failed,
                },
            )
            if not body.dry_run:
                session.commit()
            return BackfillResponse(
                asset_key=asset_key,
                dry_run=body.dry_run,
                cascade=body.cascade,
                tenant_id=tenant_id,
                project_id=body.project_id,
                partition_kind="dynamic",
                planned=planned,
                total=len(per_partition) if per_partition else len(planned),
                succeeded=succeeded,
                failed=failed,
                per_partition=per_partition,
            )

        if not isinstance(defn.partitions, PartitionSpec):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"asset {_safe_asset_key_preview(asset_key)!r} has unsupported partitions",
            )
        if body.since is None or body.until is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="since and until are required for time-partitioned backfills",
            )

        since = _utc_dt(body.since)
        until = _utc_dt(body.until)
        partition_keys_for_run = list(defn.partitions.keys_in(since, until))
        target_keys = _cascade_targets(graph, asset_key) if body.cascade else [asset_key]
        planned = [
            BackfillPlannedPartition(key=target, partition_key=partition_key)
            for target in target_keys
            for partition_key in partition_keys_for_run
        ]
        per_partition = []
        if not body.dry_run:
            try:
                result = backfill_asset(
                    session,
                    graph,
                    asset_key,
                    since=since,
                    until=until,
                    cascade=body.cascade,
                )
            except ValueError as exc:
                session.rollback()
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=str(exc),
                ) from exc
            per_partition = [
                PartitionRunResultResponse(
                    key=row.key,
                    partition_key=row.partition_key,
                    status=row.status.value,
                    duration_ms=row.duration_ms,
                    error=row.error,
                )
                for row in result.per_partition
            ]

        failed = sum(1 for row in per_partition if row.status == "failed")
        succeeded = sum(1 for row in per_partition if row.status == "success")
        record_event(
            session=session,
            event_type="admin.asset.backfill",
            actor=admin,
            outcome=("success" if body.dry_run or failed == 0 else "partial_failure"),
            target_type="asset",
            target_id=asset_key,
            details={
                "dry_run": body.dry_run,
                "cascade": body.cascade,
                "tenant_id": str(tenant_id) if tenant_id else None,
                "project_id": str(body.project_id) if body.project_id else None,
                "partition_kind": "time",
                "since": since.isoformat(),
                "until": until.isoformat(),
                "planned_count": len(planned),
                "executed_count": len(per_partition),
                "failed": failed,
            },
        )
        if not body.dry_run:
            session.commit()

    return BackfillResponse(
        asset_key=asset_key,
        dry_run=body.dry_run,
        cascade=body.cascade,
        tenant_id=tenant_id,
        project_id=body.project_id,
        partition_kind="time",
        planned=planned,
        total=len(per_partition) if per_partition else len(planned),
        succeeded=succeeded,
        failed=failed,
        per_partition=per_partition,
    )
