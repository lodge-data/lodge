"""JSON helpers for realtime materialization writeback."""

from __future__ import annotations

import json
from typing import Any

from fastapi import HTTPException, status

from backend.core.spreadsheets.workbook import (
    SpreadsheetWorkbookBoundsError,
    normalize_workbook_bounds,
)
from backend.models.documents.collab_documents import CollabDocument
from backend.models.tables.spreadsheets import SpreadsheetWorkspace
from backend.modules.assets import AssetKind

_MAX_REALTIME_MATERIALIZED_JSON_BYTES = 10 * 1024 * 1024


def _is_blocknote_materialization(value: dict[str, Any]) -> bool:
    return value.get("format") == "blocknote" and isinstance(value.get("blocks"), list)


def _normalize_realtime_materialized_json(
    session,
    collab: CollabDocument,
    materialized_json: dict[str, Any],
) -> dict[str, Any]:
    if collab.asset_kind != AssetKind.SPREADSHEET_WORKSPACE.value or collab.doc_key != "workbook":
        return materialized_json

    workspace = session.get(SpreadsheetWorkspace, collab.asset_id)
    try:
        return normalize_workbook_bounds(
            materialized_json,
            enforce_excel_limits=True,
            workbook_name=getattr(workspace, "name", None),
        )
    except SpreadsheetWorkbookBoundsError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc


def _validate_materialized_json_size(value: dict[str, Any]) -> None:
    try:
        payload = json.dumps(value, separators=(",", ":"))
    except (TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="materialized_json must be JSON serializable",
        ) from exc
    if len(payload.encode("utf-8")) > _MAX_REALTIME_MATERIALIZED_JSON_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=(f"materialized_json exceeds {_MAX_REALTIME_MATERIALIZED_JSON_BYTES} bytes"),
        )
