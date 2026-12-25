"""Basic data table list/detail/delete routes."""

from __future__ import annotations

import logging
import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlmodel import col, select

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    verify_project_access,
    verify_project_capability,
    verify_project_export_controls,
)
from backend.core.auth.base import AuthUser
from backend.core.db.owner_operations import drop_asset_table
from backend.core.ontology.branch_asset_reads import resolve_asset_metadata
from backend.core.ontology.branch_scope import branch_scope_clause
from backend.core.security.sql_safety import is_valid_data_table_name
from backend.core.tables.access.governor import CompleteCopyRefused, ReadGovernor
from backend.core.tables.access.metadata import table_metadata
from backend.core.tables.ingestion.branching import (
    branch_for_table_write,
    require_branch_owned_table,
    visible_table_or_none,
)
from backend.models.tables.data_tables import (
    STORAGE_FORMAT_ICEBERG,
    DataTable,
    DataTableRead,
)

router = APIRouter()
logger = logging.getLogger(__name__)


@router.get("", response_model=list[DataTableRead])
def list_tables(
    project_id: uuid.UUID = Query(...),
    include_archived: bool = Query(default=False),
    q: str | None = Query(default=None, max_length=200),
    include_columns: bool = Query(default=True),
    include_counts: bool = Query(default=False),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    user: AuthUser = Depends(get_current_user),
) -> list[DataTableRead]:
    """List all data tables for a project."""
    with get_session() as session:
        verify_project_access(session, project_id, user, capability="asset.read.metadata")
        verify_project_export_controls(
            session,
            project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_METADATA,
        )
        filters: list[Any] = [
            DataTable.project_id == project_id,
            DataTable.status == "active",
            branch_scope_clause(DataTable),
        ]
        if not include_archived:
            filters.append(col(DataTable.archived_at).is_(None))
        if q:
            q_trimmed = q.strip()
            if q_trimmed:
                filters.append(col(DataTable.display_name).ilike(f"%{q_trimmed}%"))
        tables = session.scalars(
            select(DataTable)
            .where(*filters)
            .order_by(col(DataTable.updated_at).desc())
            .limit(limit)
            .offset(offset)
        ).all()
        governors = ReadGovernor.for_tables(session, tables)
        return [
            table_metadata(
                session,
                table,
                governor=governors[table.id],
                include_counts=include_counts,
                include_columns=include_columns,
            )
            for table in tables
        ]


@router.get("/{table_id}", response_model=DataTableRead)
def get_table(
    table_id: uuid.UUID,
    columns_limit: int | None = Query(default=None, ge=0, le=500),
    include_maintenance: bool = Query(default=True),
    include_counts: bool = Query(default=False),
    user: AuthUser = Depends(get_current_user),
) -> DataTableRead:
    """Return metadata for one data table. Project access enforced."""
    with get_session() as session:
        resolved = resolve_asset_metadata(session, DataTable, "datatable", table_id)
        if resolved is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Table not found")
        table = resolved[0]
        verify_project_access(session, table.project_id, user, capability="asset.read.metadata")
        verify_project_export_controls(
            session,
            table.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_METADATA,
        )
        governor = ReadGovernor.for_table(session, table)
        read = table_metadata(session, table, governor=governor, include_counts=include_counts)
        if columns_limit is not None:
            read.columns = read.columns[:columns_limit]
        maintenance_visible = False
        if include_maintenance and table.storage_format == STORAGE_FORMAT_ICEBERG:
            try:
                ReadGovernor.for_complete_copy(session, table)
                maintenance_visible = True
            except CompleteCopyRefused:
                # Physical file and row totals describe the whole population.
                maintenance_visible = False
        if maintenance_visible:
            try:
                from backend.core.tables.iceberg.maintenance import inspect_iceberg_maintenance

                read.iceberg_maintenance = inspect_iceberg_maintenance(table).as_dict()
            except Exception:
                logger.debug(
                    "Failed to inspect Iceberg maintenance health for DataTable %s",
                    table.id,
                    exc_info=True,
                )
        return read


@router.delete("/{table_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_table(
    table_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> None:
    """Delete a data table and its underlying Postgres table."""
    with get_session() as session:
        dt = visible_table_or_none(session, table_id)
        if dt is None:
            raise HTTPException(status_code=404, detail="Table not found")
        verify_project_access(session, dt.project_id, user, capability="asset.read.content")
        verify_project_capability(session, dt.project_id, user, "asset.write.content")
        verify_project_export_controls(
            session,
            dt.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        branch = branch_for_table_write(session, project_id=dt.project_id)
        try:
            dt = require_branch_owned_table(session, branch, dt, action="delete it")
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

        pg_name = dt.pg_table_name
        if not is_valid_data_table_name(pg_name):
            raise HTTPException(status_code=500, detail="Invalid table reference")

        from backend.core.tables.transactions.common import _acquire_datatable_write_lock

        _acquire_datatable_write_lock(session, dt.id)

        if branch is not None:
            from backend.modules.project_branches.copy_on_write import (
                record_working_copy_change,
            )

            record_working_copy_change(
                session,
                dt,
                resource_kind="datatable",
                display_name=dt.display_name,
                change_type="deleted",
                details={"row_count": dt.row_count},
            )

        drop_asset_table(session, pg_name)
        session.delete(dt)
        session.commit()
        logger.info(
            "Deleted table %s (%s); unreferenced storage cleanup queued at commit",
            dt.display_name,
            pg_name,
        )
