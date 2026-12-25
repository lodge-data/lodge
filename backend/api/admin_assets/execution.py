"""Asset graph execution queue routes for admin assets."""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import text
from sqlmodel import col, select

from backend.api.admin_assets.query_helpers import (
    _execution_row,
    asset_graph_execution_summary,
)
from backend.api.admin_assets.schemas import (
    AssetGraphExecutionRow,
    AssetGraphExecutionsResponse,
    AssetRunResultResponse,
    MaterializeResponse,
)
from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import get_session
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import get_tenant_id
from backend.core.ops.audit_log import record_event
from backend.models.assets.graph_executions import AssetGraphExecution, AssetGraphExecutionStatus
from backend.modules.asset_graph.dispatch.drain_after_commit import (
    schedule_asset_graph_drain_after_commit,
)

router = APIRouter()
logger = logging.getLogger(__name__)


def _request_graph_backend_cancel(execution_id: uuid.UUID) -> None:
    """Interrupt this execution's active SQL, if it is currently running."""
    prefix = f"graph-projection:{execution_id}:"
    try:
        with get_session() as session:
            session.execute(
                text(
                    """
                    SELECT pg_cancel_backend(pid)
                    FROM pg_stat_activity
                    WHERE usename = current_user
                      AND pid <> pg_backend_pid()
                      AND application_name LIKE :prefix || '%'
                    """
                ),
                {"prefix": prefix},
            ).all()
            session.commit()
    except Exception:  # noqa: BLE001 - cancellation remains durable if probe fails
        logger.warning(
            "could not interrupt active graph SQL for execution %s; timeout remains active",
            execution_id,
            exc_info=True,
        )


@router.get(
    "/assets/executions",
    response_model=AssetGraphExecutionsResponse,
    status_code=status.HTTP_200_OK,
)
def list_asset_graph_executions(
    queue: bool = Query(default=True),
    limit: int = Query(default=50, ge=1, le=500),
    _admin: AuthUser = Depends(require_tenant_capability("tenant.asset.manage")),
) -> AssetGraphExecutionsResponse:
    """List recent asset-graph executions with queue-scale aggregate telemetry."""
    tenant_id = get_tenant_id()
    now = datetime.now(timezone.utc)
    with get_session() as session:
        stmt = select(AssetGraphExecution).order_by(col(AssetGraphExecution.updated_at).desc())
        if tenant_id is None:
            stmt = stmt.where(col(AssetGraphExecution.tenant_id).is_(None))
        else:
            stmt = stmt.where(col(AssetGraphExecution.tenant_id) == tenant_id)
        if queue:
            stmt = stmt.where(
                col(AssetGraphExecution.status).in_(
                    [
                        AssetGraphExecutionStatus.QUEUED,
                        AssetGraphExecutionStatus.RUNNING,
                        AssetGraphExecutionStatus.DEAD_LETTER,
                        AssetGraphExecutionStatus.CANCELLED,
                    ]
                )
            )
        rows = list(session.exec(stmt.limit(limit + 1)).all())
        summary = asset_graph_execution_summary(
            session,
            tenant_id=tenant_id,
            queue_only=queue,
            now=now,
        )

    visible = rows[:limit]
    return AssetGraphExecutionsResponse(
        rows=[_execution_row(row) for row in visible],
        total=len(visible),
        truncated=len(rows) > limit,
        summary=summary,
    )


@router.post(
    "/assets/executions/{execution_id}/retry",
    response_model=MaterializeResponse,
    status_code=status.HTTP_200_OK,
)
def retry_asset_graph_execution(
    execution_id: uuid.UUID,
    admin: AuthUser = Depends(require_tenant_capability("tenant.asset.manage")),
) -> MaterializeResponse:
    """Requeue a failed asset-graph execution for the worker drain."""
    tenant_id = get_tenant_id()
    with get_session() as session:
        execution = session.exec(
            select(AssetGraphExecution)
            .where(col(AssetGraphExecution.id) == execution_id)
            .with_for_update()
        ).one_or_none()
        if execution is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="asset graph execution not found",
            )
        if tenant_id is None:
            if execution.tenant_id is not None:
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="forbidden")
        elif execution.tenant_id != tenant_id:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="forbidden")
        if execution.status not in {
            AssetGraphExecutionStatus.QUEUED,
            AssetGraphExecutionStatus.DEAD_LETTER,
            AssetGraphExecutionStatus.CANCELLED,
        }:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="only queued, cancelled, or dead-lettered executions can be retried",
            )

        execution_asset_key = execution.asset_key
        execution_partition_key = execution.partition_key
        now = datetime.now(timezone.utc)
        execution_branch_id = execution.project_branch_id
        execution.status = AssetGraphExecutionStatus.QUEUED
        execution.last_started_at = None
        execution.last_finished_at = None
        execution.last_error = None
        execution.cancel_requested_at = None
        execution.next_attempt_at = now
        execution.dead_lettered_at = None
        execution.stage = None
        execution.active_stage_started_at = None
        execution.active_stage_heartbeat_at = None
        execution.rows_processed = 0
        execution.rows_total = 0
        execution.telemetry = {}
        session.add(execution)
        record_event(
            session=session,
            event_type="admin.asset.execution.retry",
            actor=admin,
            outcome="success",
            target_type="asset_graph_execution",
            target_id=str(execution.id),
            details={
                "asset_key": execution.asset_key,
                "partition_key": execution.partition_key,
                "disposition": "queued",
            },
        )
        # The row is durable before the broker offer. The scheduler's durable
        # sweep recovers it if the broker is temporarily unavailable.
        schedule_asset_graph_drain_after_commit(session, branch_id=execution_branch_id)
        session.commit()

    return MaterializeResponse(
        asset_key=execution_asset_key,
        partition_key=execution_partition_key,
        succeeded=0,
        failed=0,
        skipped=0,
        per_asset=[
            AssetRunResultResponse(
                key=execution_asset_key,
                status=AssetGraphExecutionStatus.QUEUED,
                duration_ms=0,
            )
        ],
    )


@router.post(
    "/assets/executions/{execution_id}/cancel",
    response_model=AssetGraphExecutionRow,
    status_code=status.HTTP_200_OK,
)
def cancel_asset_graph_execution(
    execution_id: uuid.UUID,
    admin: AuthUser = Depends(require_tenant_capability("tenant.asset.manage")),
) -> AssetGraphExecutionRow:
    """Cancel queued or running asset-graph work."""
    tenant_id = get_tenant_id()
    with get_session() as session:
        execution = session.get(AssetGraphExecution, execution_id)
        if execution is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="asset graph execution not found",
            )
        if tenant_id is None:
            if execution.tenant_id is not None:
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="forbidden")
        elif execution.tenant_id != tenant_id:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="forbidden")

        if execution.status == AssetGraphExecutionStatus.CANCELLED:
            return _execution_row(execution)
        if execution.status == AssetGraphExecutionStatus.SUCCEEDED:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="succeeded executions cannot be cancelled",
            )

        now = datetime.now(timezone.utc)
        previous_status = execution.status
        execution.status = AssetGraphExecutionStatus.CANCELLED
        execution.last_error = "cancelled by admin"
        execution.last_finished_at = now
        execution.cancel_requested_at = now
        execution.dead_lettered_at = None
        execution.next_attempt_at = now
        session.add(execution)
        record_event(
            session=session,
            event_type="admin.asset.execution.cancel",
            actor=admin,
            outcome="success",
            target_type="asset_graph_execution",
            target_id=str(execution.id),
            details={
                "asset_key": execution.asset_key,
                "partition_key": execution.partition_key,
                "previous_status": previous_status,
            },
        )
        session.commit()
        session.refresh(execution)
        response = _execution_row(execution)
    _request_graph_backend_cancel(execution_id)
    return response
