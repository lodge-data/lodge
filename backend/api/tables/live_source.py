"""Read a row from a table's current Google Sheets source."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, RootModel

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    verify_project_access,
    verify_project_export_controls,
)
from backend.core.auth.base import AuthUser
from backend.core.connectors.providers.google_drive.live_selection import file_in_selection
from backend.core.connectors.providers.google_drive.sheets_writeback import (
    _a1,
    _read,
    _token_for_connection,
)
from backend.core.connectors.writers import ConnectorWriteError, WriteContext
from backend.core.connectors.writers.connection import write_connection
from backend.core.db.session import get_session as session_factory
from backend.core.tables.access.governor import CompleteCopyRefused, ReadGovernor
from backend.core.tables.ingestion.branching import visible_table_or_none
from backend.core.tables.ingestion.column_schema import (
    is_internal_column,
    sanitize_and_deduplicate_columns,
)

router = APIRouter()


class LiveRowRequest(BaseModel):
    key_column: str = Field(min_length=1, max_length=256)
    key_value: str = Field(min_length=1, max_length=1024)


class LiveSourceRow(RootModel[dict[str, str]]):
    """The row's displayed values, keyed by the source's own column headers."""


@router.post("/{table_id}/live-source-row", response_model=LiveSourceRow)
def read_live_source_row(
    table_id: uuid.UUID,
    body: LiveRowRequest,
    project_id: uuid.UUID | None = Query(default=None),
    user: AuthUser = Depends(get_current_user),
) -> dict[str, str]:
    """Read only an authorized, schema-matched registered source table."""
    with get_session() as session:
        table = visible_table_or_none(session, table_id)
        if (
            table is None
            or table.archived_at is not None
            or (project_id is not None and table.project_id != project_id)
        ):
            raise HTTPException(status_code=404, detail="Table not found")
        verify_project_access(session, table.project_id, user, capability="asset.read.content")
        verify_project_access(session, table.project_id, user, capability="connector.read")
        verify_project_export_controls(
            session, table.project_id, user, operation=ProjectPolicyOperation.ASSET_READ_CONTENT
        )
        try:
            ReadGovernor.for_complete_copy(session, table)
        except (CompleteCopyRefused, PermissionError) as exc:
            raise HTTPException(status_code=404, detail="Table not found") from exc
        if (
            not table.connector_config_id
            or not table.source_path
            or "#sheet=" not in table.source_path
        ):
            raise HTTPException(
                status_code=409, detail="This table has no live spreadsheet source."
            )
        spreadsheet, sheet = table.source_path.split("#sheet=", 1)
        if not spreadsheet or not sheet:
            raise HTTPException(
                status_code=409, detail="This table has no live spreadsheet source."
            )
        columns = [c["name"] for c in table.columns if not is_internal_column(c["name"])]
        context = WriteContext(
            session_factory=session_factory,
            connector_id=table.connector_config_id,
            project_id=table.project_id,
            tenant_id=table.tenant_id,
            actor_id=user.user_id,
            background=False,
        )
    try:
        connection = write_connection(context, "google_drive", "read")
        token = _token_for_connection(connection, "read")
        if not file_in_selection(context, token, connection.config, spreadsheet):
            raise HTTPException(
                status_code=404, detail="Spreadsheet is outside the connection selection."
            )
        tab = _read(context, token, spreadsheet, [_a1(sheet)])[sheet]
        raw_headers = [
            str(cell.get("formattedValue") or "").strip()
            for cell in (tab.rows[0] if tab.rows else [])
        ]
        if (
            not raw_headers
            or not all(raw_headers)
            or tab.duplicates
            or sanitize_and_deduplicate_columns(raw_headers) != columns
        ):
            raise HTTPException(
                status_code=409,
                detail="The source columns changed. Sync the table before reading the live row.",
            )
        index = tab.keyed_row(body.key_column, body.key_value)
        if any(
            cell.get("userEnteredValue") or cell.get("formattedValue")
            for cell in tab.rows[index][len(raw_headers) :]
        ):
            raise HTTPException(
                status_code=409,
                detail="The source row contains values without column headers.",
            )
        return {header: tab.shown(tab.rows[index], i) for i, header in enumerate(raw_headers)}
    except ConnectorWriteError as exc:
        raise HTTPException(status_code=exc.status_code or 502, detail=str(exc)) from exc
