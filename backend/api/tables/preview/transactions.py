"""Transaction history and historical preview routes for DataTables."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy.exc import IntegrityError
from sqlmodel import col, select

from backend.api.auth import get_current_user
from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    parse_actor,
    verify_project_access,
    verify_project_export_controls,
)
from backend.core.auth.base import AuthUser
from backend.core.ops.audit_log import record_event
from backend.core.tables.access.governor import ReadGovernor
from backend.core.tables.ingestion.branching import visible_table_or_none
from backend.core.tables.ingestion.core import is_internal_column
from backend.models.base import utcnow
from backend.models.connectors.ingestion_jobs import IngestionJob
from backend.models.tables.restore_runs import (
    ACTIVE_RESTORE_STATUSES,
    TERMINAL_RESTORE_STATUSES,
    DataTableRestoreRun,
    DataTableRestoreRunRead,
)
from backend.models.tables.transactions import DataTableTransaction, DataTableTransactionRead

router = APIRouter()


@router.get(
    "/{table_id}/transactions",
    response_model=list[DataTableTransactionRead],
)
def list_table_transactions(
    table_id: uuid.UUID,
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    user: AuthUser = Depends(get_current_user),
) -> list[DataTableTransactionRead]:
    """List transactions for a DataTable, newest commit first."""
    with get_session() as session:
        dt = visible_table_or_none(session, table_id)
        if dt is None:
            raise HTTPException(status_code=404, detail="Table not found")
        verify_project_access(session, dt.project_id, user, capability="asset.read.metadata")
        verify_project_export_controls(
            session,
            dt.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
        )
        rows = session.scalars(
            select(DataTableTransaction)
            .where(DataTableTransaction.datatable_id == table_id)
            .order_by(
                col(DataTableTransaction.committed_at).desc(),
                col(DataTableTransaction.created_at).desc(),
            )
            .limit(limit)
            .offset(offset)
        ).all()
        governors = ReadGovernor.for_schemas(session, dt, [row.schema_snapshot for row in rows])
        result: list[DataTableTransactionRead] = []
        for row, governor in zip(rows, governors, strict=True):
            payload = DataTableTransactionRead.model_validate(row)
            allowed = set(
                governor.visible_columns([column["name"] for column in payload.schema_snapshot])
            )
            payload.schema_snapshot = [
                column
                for column in payload.schema_snapshot
                if column["name"] in allowed and not is_internal_column(column["name"])
            ]
            if not governor.unrestricted:
                payload.row_count = None
                payload.effective_row_count = None
            payload.is_current = row.id == dt.live_transaction_id
            result.append(payload)
        return result


@router.get("/{table_id}/restore-runs", response_model=list[DataTableRestoreRunRead])
def list_table_restore_runs(
    table_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> list[DataTableRestoreRunRead]:
    with get_session() as session:
        dt = visible_table_or_none(session, table_id)
        if dt is None:
            raise HTTPException(status_code=404, detail="Table not found")
        verify_project_access(session, dt.project_id, user, capability="asset.read.metadata")
        rows = session.scalars(
            select(DataTableRestoreRun)
            .where(DataTableRestoreRun.datatable_id == dt.id)
            .order_by(col(DataTableRestoreRun.created_at).desc())
            .limit(20)
        ).all()
        return [DataTableRestoreRunRead.model_validate(row) for row in rows]


@router.post(
    "/{table_id}/transactions/{transaction_id}/restore",
    response_model=DataTableRestoreRunRead,
    status_code=status.HTTP_202_ACCEPTED,
)
def enqueue_table_transaction_restore(
    table_id: uuid.UUID,
    transaction_id: uuid.UUID,
    request: Request,
    user: AuthUser = Depends(require_tenant_capability("tenant.asset.manage")),
) -> DataTableRestoreRunRead:
    with get_session() as session:
        dt = visible_table_or_none(session, table_id)
        if dt is None:
            raise HTTPException(status_code=404, detail="Table not found")
        verify_project_access(session, dt.project_id, user, capability="asset.read.content")
        verify_project_export_controls(
            session,
            dt.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        tx = session.get(DataTableTransaction, transaction_id)
        if tx is None or tx.datatable_id != dt.id:
            raise HTTPException(status_code=404, detail="Version not found")
        if dt.live_transaction_id == tx.id:
            raise HTTPException(status_code=409, detail="This version is already current")
        if dt.connector_config_id is not None:
            writer = session.scalars(
                select(IngestionJob).where(
                    IngestionJob.connector_id == dt.connector_config_id,
                    col(IngestionJob.status).in_(["pending", "running"]),
                )
            ).first()
            if writer is not None:
                raise HTTPException(
                    status_code=409,
                    detail="Stop the active connector run before restoring this table.",
                )
        active = session.scalars(
            select(DataTableRestoreRun).where(
                DataTableRestoreRun.datatable_id == dt.id,
                col(DataTableRestoreRun.status).in_(ACTIVE_RESTORE_STATUSES),
            )
        ).first()
        if active is not None:
            raise HTTPException(status_code=409, detail="A restore is already in progress")
        run = DataTableRestoreRun(
            tenant_id=dt.tenant_id,
            project_branch_id=dt.project_branch_id,
            project_id=dt.project_id,
            datatable_id=dt.id,
            source_transaction_id=tx.id,
            requested_by=parse_actor(user),
            progress={"phase": "queued", "percent": 0},
        )
        session.add(run)
        try:
            session.flush()
        except IntegrityError as exc:
            session.rollback()
            raise HTTPException(status_code=409, detail="A restore is already in progress") from exc
        record_event(
            session=session,
            event_type="datatable.restore.queued",
            actor=user,
            target_type="datatable",
            target_id=str(dt.id),
            ip_address=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"),
            details={"restore_run_id": str(run.id), "source_transaction_id": str(tx.id)},
            required=True,
        )
        session.commit()
        session.refresh(run)
        response = DataTableRestoreRunRead.model_validate(run)
    try:
        from backend.workers.operations.datatable_restores import run_datatable_restore

        run_datatable_restore.send(str(response.id))
    except Exception as exc:
        with get_session() as session:
            failed = session.get(DataTableRestoreRun, response.id)
            if failed is not None:
                failed.status = "failed"
                failed.error_text = "Could not enqueue restore. Check the worker and Redis."
                failed.completed_at = utcnow()
                session.add(failed)
                session.commit()
        raise HTTPException(status_code=503, detail="Could not enqueue restore") from exc
    return response


@router.post("/{table_id}/restore-runs/{run_id}/cancel", response_model=DataTableRestoreRunRead)
def cancel_table_restore(
    table_id: uuid.UUID,
    run_id: uuid.UUID,
    request: Request,
    user: AuthUser = Depends(require_tenant_capability("tenant.asset.manage")),
) -> DataTableRestoreRunRead:
    with get_session() as session:
        dt = visible_table_or_none(session, table_id)
        if dt is None:
            raise HTTPException(status_code=404, detail="Table not found")
        verify_project_access(session, dt.project_id, user, capability="asset.read.content")
        verify_project_export_controls(
            session,
            dt.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        run = session.get(DataTableRestoreRun, run_id)
        if run is None or run.datatable_id != dt.id:
            raise HTTPException(status_code=404, detail="Restore not found")
        if run.status in TERMINAL_RESTORE_STATUSES:
            raise HTTPException(
                status_code=409,
                detail=f"A {run.status} restore cannot be cancelled",
            )
        run.cancel_requested = True
        if run.status == "queued":
            run.status = "cancelled"
            run.completed_at = utcnow()
            run.progress = {"phase": "cancelled", "percent": 100}
        else:
            run.status = "cancelling"
        session.add(run)
        record_event(
            session=session,
            event_type="datatable.restore.cancel_requested",
            actor=user,
            target_type="datatable",
            target_id=str(dt.id),
            ip_address=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"),
            details={"restore_run_id": str(run.id)},
            required=True,
        )
        session.refresh(run)
        return DataTableRestoreRunRead.model_validate(run)


@router.get("/{table_id}/transactions/{transaction_id}/preview")
def preview_table_transaction(
    table_id: uuid.UUID,
    transaction_id: uuid.UUID,
    limit: int = Query(default=20, ge=1, le=200),
    user: AuthUser = Depends(get_current_user),
) -> dict:
    """Read rows from a historical transaction's Parquet blob."""
    from backend.core.tables.transactions import (
        TransactionCommitError,
        read_transaction_rows,
    )

    with get_session() as session:
        dt = visible_table_or_none(session, table_id)
        if dt is None:
            raise HTTPException(status_code=404, detail="Table not found")
        verify_project_access(session, dt.project_id, user, capability="asset.read.content")
        verify_project_export_controls(
            session,
            dt.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
        )

        tx = session.get(DataTableTransaction, transaction_id)
        if tx is None or tx.datatable_id != table_id:
            raise HTTPException(status_code=404, detail="Transaction not found")

        try:
            df = read_transaction_rows(session, transaction_id, limit=limit)
        except TransactionCommitError as exc:
            raise HTTPException(
                status_code=status.HTTP_410_GONE,
                detail=str(exc),
            ) from exc

    visible_columns = [
        {"name": column["name"], "type": column["type"]}
        for column in tx.schema_snapshot
        if not is_internal_column(column["name"]) and column["name"] in df.columns
    ]
    visible_rows = [
        {key: value for key, value in row.items() if not is_internal_column(key)}
        for row in df.to_dict(orient="records")
    ]
    return {
        "table": dt.display_name,
        "transaction_id": str(transaction_id),
        "committed_at": tx.committed_at.isoformat(),
        "transaction_type": tx.transaction_type,
        "columns": visible_columns,
        "rows": visible_rows,
        "total_rows": None,
        "source": "parquet_transaction",
    }


__all__ = [
    "cancel_table_restore",
    "enqueue_table_transaction_restore",
    "list_table_restore_runs",
    "list_table_transactions",
    "preview_table_transaction",
    "router",
]
