"""Worker actor for governed DataTable time-travel restores."""

from __future__ import annotations

import hashlib
import logging
import uuid

import dramatiq
from sqlmodel import col, select

import backend.workers.runtime as runtime
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.ops.audit_log import record_event
from backend.core.tables.ingestion.core import is_internal_column
from backend.core.tables.transactions.common import _acquire_datatable_write_lock
from backend.models.access.users import User
from backend.models.base import utcnow
from backend.models.connectors.ingestion_jobs import IngestionJob
from backend.models.tables.data_tables import DataTable
from backend.models.tables.restore_runs import (
    TERMINAL_RESTORE_STATUSES,
    DataTableRestoreRun,
)
from backend.models.tables.transactions import DataTableTransaction

logger = logging.getLogger(__name__)


class DataTableRestoreError(RuntimeError):
    """Operator-readable restore failure safe to persist in the UI."""


def _claim(run_id: uuid.UUID) -> DataTableRestoreRun | None:
    with runtime.get_session() as session:
        run = session.exec(
            select(DataTableRestoreRun).where(DataTableRestoreRun.id == run_id).with_for_update()
        ).one_or_none()
        if run is None:
            raise RuntimeError(f"DataTable restore {run_id} no longer exists")
        if run.status in TERMINAL_RESTORE_STATUSES or run.status == "running":
            return None
        if run.cancel_requested:
            run.status = "cancelled"
            run.completed_at = utcnow()
            run.progress = {"phase": "cancelled", "percent": 100}
            session.add(run)
            session.commit()
            return None
        run.status = "running"
        run.started_at = run.started_at or utcnow()
        run.progress = {"phase": "reading historical version", "percent": 10}
        session.add(run)
        session.commit()
        session.refresh(run)
        session.expunge(run)
        return run


def _set(run_id: uuid.UUID, **values: object) -> None:
    with runtime.get_session() as session:
        run = session.get(DataTableRestoreRun, run_id)
        if run is None:
            raise RuntimeError(f"DataTable restore {run_id} no longer exists")
        for key, value in values.items():
            setattr(run, key, value)
        session.add(run)
        session.commit()


def _cancelled(run_id: uuid.UUID) -> bool:
    with runtime.get_session() as session:
        run = session.get(DataTableRestoreRun, run_id)
        if run is None:
            raise RuntimeError(f"DataTable restore {run_id} no longer exists")
        if not run.cancel_requested:
            return False
        run.status = "cancelled"
        run.completed_at = utcnow()
        run.progress = {"phase": "cancelled", "percent": 100}
        session.add(run)
        session.commit()
        return True


def _run(run_id: uuid.UUID) -> None:
    claimed = _claim(run_id)
    if claimed is None:
        return
    with runtime.get_session() as session:
        table = session.get(DataTable, claimed.datatable_id)
        source = session.get(DataTableTransaction, claimed.source_transaction_id)
        if table is None or source is None or source.datatable_id != table.id:
            raise DataTableRestoreError("The selected table version is no longer available")
        from backend.core.tables.access.governor import CompleteCopyRefused, ReadGovernor
        from backend.core.tables.access.scope import ACCESS_TUPLE_COLUMN
        from backend.core.tables.duckdb import read_datatable_arrow

        # A restored version keeps each row's access tuple, so it is read whole.
        try:
            governor = ReadGovernor.for_complete_copy(session, table)
        except CompleteCopyRefused as exc:
            raise DataTableRestoreError(
                "Restoring a table version needs access to all of its rows and columns"
            ) from exc
        arrow = read_datatable_arrow(
            session,
            table,
            transaction_id=source.id,
            governor=governor,
        )
        visible_names = [
            name
            for name in arrow.column_names
            if not is_internal_column(name) or name == ACCESS_TUPLE_COLUMN
        ]
        frame = arrow.select(visible_names).to_pandas()
        schema_snapshot = [
            column
            for column in source.schema_snapshot
            if not is_internal_column(str(column.get("name") or ""))
        ]

    _set(
        run_id,
        progress={
            "phase": "preparing restored version",
            "percent": 65,
            "rows": len(frame),
        },
    )
    if _cancelled(run_id):
        return

    from backend.core.tables.transactions import commit_snapshot

    with runtime.get_session() as session:
        run = session.get(DataTableRestoreRun, run_id)
        assert run is not None
        table = session.get(DataTable, run.datatable_id)
        if table is None:
            raise DataTableRestoreError("The table no longer exists")
        _acquire_datatable_write_lock(session, table.id)
        if table.connector_config_id is not None:
            writer = session.scalars(
                select(IngestionJob).where(
                    IngestionJob.connector_id == table.connector_config_id,
                    col(IngestionJob.status).in_(["pending", "running"]),
                )
            ).first()
            if writer is not None:
                raise DataTableRestoreError(
                    "A connector began writing this table after the restore was queued. "
                    "Stop that run, then restore again."
                )
        digest = hashlib.sha256(
            f"restore\0{run.id}\0{run.source_transaction_id}".encode()
        ).hexdigest()
        committed = commit_snapshot(
            session,
            datatable_id=table.id,
            df=frame,
            schema_snapshot=schema_snapshot,
            idempotency_key=f"restore:{digest}",
            committed_by=run.requested_by,
            message=f"Restored complete table from version {run.source_transaction_id}",
            materialization_context={
                "operation": "restore",
                "restore_run_id": str(run.id),
                "source_transaction_id": str(run.source_transaction_id),
            },
        )
        run.restored_transaction_id = committed.transaction_id
        run.status = "succeeded"
        run.completed_at = utcnow()
        run.progress = {
            "phase": "complete",
            "percent": 100,
            "rows": committed.row_count,
        }
        session.add(run)
        requested_by = session.get(User, run.requested_by)
        record_event(
            session=session,
            event_type="datatable.restore.completed",
            actor_email=requested_by.email if requested_by is not None else None,
            target_type="datatable",
            target_id=str(table.id),
            details={
                "restore_run_id": str(run.id),
                "source_transaction_id": str(run.source_transaction_id),
                "restored_transaction_id": str(committed.transaction_id),
                "row_count": committed.row_count,
            },
            required=True,
        )


@dramatiq.actor(max_retries=0, queue_name="background")
def run_datatable_restore(run_id: str) -> None:
    try:
        parsed = uuid.UUID(run_id)
    except ValueError:
        logger.warning("Ignoring invalid DataTable restore id %r", run_id)
        return
    with runtime.get_session() as session:
        discovered = session.exec(
            select(DataTableRestoreRun.id, DataTableRestoreRun.project_branch_id)
            .where(DataTableRestoreRun.id == parsed)
            .execution_options(include_all_project_branches=True)
        ).one_or_none()
    if discovered is None:
        logger.warning("DataTable restore %s no longer exists", parsed)
        return
    branch_id = discovered.project_branch_id
    try:
        with selected_branch_scope(branch_id):
            _run(parsed)
    except Exception as exc:
        logger.exception("DataTable restore %s failed", parsed)
        try:
            with selected_branch_scope(branch_id):
                with runtime.get_session() as session:
                    run = session.get(DataTableRestoreRun, parsed)
                    if run is not None:
                        run.status = "failed"
                        run.completed_at = utcnow()
                        run.error_text = (
                            str(exc)
                            if isinstance(exc, DataTableRestoreError)
                            else "Restore failed. Ask an administrator to check the worker logs."
                        )
                        run.progress = {"phase": "failed", "percent": 100}
                        session.add(run)
                        requested_by = session.get(User, run.requested_by)
                        record_event(
                            session=session,
                            event_type="datatable.restore.failed",
                            actor_email=(requested_by.email if requested_by is not None else None),
                            target_type="datatable",
                            target_id=str(run.datatable_id),
                            details={
                                "restore_run_id": str(run.id),
                                "source_transaction_id": str(run.source_transaction_id),
                                "error_kind": type(exc).__name__,
                            },
                            required=True,
                        )
        except Exception:
            logger.exception("Could not persist DataTable restore failure for %s", parsed)
        raise


__all__ = ["run_datatable_restore"]
