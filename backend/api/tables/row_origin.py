"""Where one table row came from, one hop at a time.

The value lineage dialog walks this route from a property's source row down
to the spreadsheet cell: each call names the row, its place in a synced sheet,
the step that wrote it and the input rows it was built from.
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlmodel import Session

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    verify_project_access,
    verify_project_capability,
    verify_project_export_controls,
)
from backend.api.tables.preview.locate import source_row_identity
from backend.core.auth.base import AuthUser
from backend.core.connectors.security.accounts import require_connection_visible
from backend.core.tables import row_origin
from backend.core.tables.branches.resolver import BranchResolveError, resolve_read_transaction
from backend.core.tables.ingestion.branching import visible_table_or_none
from backend.core.tables.ingestion.column_schema import INTERNAL_ROW_ID_COLUMN
from backend.core.tables.row_origin_columns import column_sources
from backend.core.tables.storage.tiered_read import TieredReadError
from backend.core.transforms.lineage.row_sources import MAX_ROW_ID_LENGTH
from backend.models.connectors.configs import ConnectorConfig
from backend.models.tables.transactions import DataTableTransaction

router = APIRouter()


def _sees_connector(session: Session, user: AuthUser, connector: ConnectorConfig) -> bool:
    """Whether the reader may open this connector, by the connector route's own checks."""
    try:
        verify_project_capability(session, connector.project_id, user, "connector.read")
        require_connection_visible(session, connector, actor_id=user.user_id)
    except HTTPException:
        return False
    return True


@router.get("/{table_id}/row-origin")
def get_table_row_origin(
    table_id: uuid.UUID,
    row_key: str | None = Query(default=None, min_length=1, max_length=512),
    row_id: str | None = Query(default=None, min_length=1, max_length=MAX_ROW_ID_LENGTH),
    branch: uuid.UUID | None = Query(default=None),
    as_of_transaction: uuid.UUID | None = Query(default=None),
    sources_offset: int = Query(default=0, ge=0),
    sources_limit: int = Query(default=50, ge=1, le=row_origin.MAX_SOURCES_PAGE),
    user: AuthUser = Depends(get_current_user),
) -> dict[str, Any]:
    if (row_key is None) == (row_id is None):
        raise HTTPException(status_code=422, detail="Name the row by row_key or by row_id.")
    with get_session() as session:
        table = visible_table_or_none(session, table_id)
        if table is None or table.archived_at is not None:
            raise HTTPException(status_code=404, detail="Table not found")
        verify_project_access(session, table.project_id, user, capability="asset.read.content")
        verify_project_export_controls(
            session,
            table.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
        )
        try:
            transaction_id = resolve_read_transaction(
                session,
                datatable_id=table.id,
                branch_id=branch,
                transaction_id=as_of_transaction,
            )
        except BranchResolveError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        identity = (
            source_row_identity(session, table, row_key)
            if row_key is not None
            else row_origin.row_id_identity(row_id or "")
        )
        try:
            found, served = row_origin.find_row(session, table, identity, transaction_id)
        except TieredReadError as exc:
            raise HTTPException(
                status_code=410,
                detail="The version of this table that held the row is no longer kept.",
            ) from exc
        made_by = row_origin.producer(session, table)
        # Input ids are named only through the sources, which leave out tables
        # the reader may not see.
        producer_inputs = made_by.pop("inputs") if made_by else []
        snapshot = session.get(DataTableTransaction, served) if served else None
        if snapshot is not None and snapshot.datatable_id != table.id:
            raise HTTPException(status_code=404, detail="Table version not found")
        response: dict[str, Any] = {
            "table": {"id": str(table.id), "name": table.display_name},
            "transaction_id": str(served) if served else None,
            "found": found is not None,
            "producer": made_by,
            "committed_at": snapshot.committed_at if snapshot else None,
            "is_current": served == table.live_transaction_id if served else None,
        }
        if found is None:
            return response | {"row": None, "sheet": None, "sources": None}
        sheet = row_origin.sheet_location(
            session,
            table,
            found.values,
            reader_sees_connector=lambda connector: _sees_connector(session, user, connector),
        )
        sources = row_origin.row_sources(
            session,
            table,
            found.values,
            producer_inputs,
            offset=sources_offset,
            limit=sources_limit,
        )
        readable_inputs = {item["table_id"] for item in sources["inputs"]}
        return response | {
            "row": {
                "number": found.index + 1,
                "row_id": found.values.get(INTERNAL_ROW_ID_COLUMN),
                "matching_rows": found.matching_rows,
                "cells": row_origin.row_cells(
                    found.values, row_origin.user_columns(table, snapshot), sheet
                ),
            },
            "sheet": sheet,
            "sources": sources,
            "column_sources": column_sources(
                session, table, snapshot, found.values, readable_inputs
            ),
        }
