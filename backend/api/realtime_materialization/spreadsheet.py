"""Spreadsheet workspace realtime materialization writeback."""

from __future__ import annotations

from typing import Any

from backend.models.assets.provenance_operations import ORIGIN_HUMAN_AUTHORED
from backend.models.documents.collab_documents import CollabDocument
from backend.models.tables.spreadsheets import SpreadsheetWorkspace
from backend.modules.assets import AssetKind
from backend.modules.provenance.mutation_gateway import record_asset_state_write


def _apply_spreadsheet_writeback(
    session,
    collab: CollabDocument,
    *,
    materialized_json: dict[str, Any],
) -> None:
    workspace = session.get(SpreadsheetWorkspace, collab.asset_id)
    if workspace is None:
        return

    from backend.api.spreadsheet_workspace import (
        _preserve_server_lodge_custom,
    )

    next_state = _preserve_server_lodge_custom(materialized_json, workspace.state_json)
    record_asset_state_write(
        session,
        target_kind=AssetKind.SPREADSHEET_WORKSPACE,
        target_id=workspace.id,
        project_id=workspace.project_id,
        tenant_id=workspace.tenant_id,
        actor_id=collab.updated_by,
        operation_type="realtime_checkpoint",
        tool_name="realtime.materialization",
        unit_key="asset:whole",
        locator={},
        origin_class=ORIGIN_HUMAN_AUTHORED,
        metadata_json={"collab_document_id": str(collab.id), "doc_key": collab.doc_key},
    )
    workspace.state_json = next_state
    session.add(workspace)
