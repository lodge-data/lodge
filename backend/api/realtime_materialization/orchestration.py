"""Realtime materialization writeback orchestration."""

from __future__ import annotations

from typing import Any

from backend.api.realtime_materialization.document import _apply_document_writeback
from backend.api.realtime_materialization.json_helpers import (
    _is_blocknote_materialization,
    _normalize_realtime_materialized_json,
    _validate_materialized_json_size,
)
from backend.api.realtime_materialization.spreadsheet import _apply_spreadsheet_writeback
from backend.api.realtime_materialization.transform import _apply_transform_writeback
from backend.models.documents.collab_documents import CollabDocument
from backend.modules.assets import AssetKind


def _apply_materialized_update(
    session,
    collab: CollabDocument,
    *,
    materialized_text: str | None,
    materialized_json: dict[str, Any] | None,
) -> None:
    if materialized_text is not None:
        collab.materialized_text = materialized_text
    next_materialized_json = materialized_json
    if materialized_json is not None:
        _validate_materialized_json_size(materialized_json)
        next_materialized_json = _normalize_realtime_materialized_json(
            session,
            collab,
            materialized_json,
        )
        collab.materialized_json = next_materialized_json
        if _is_blocknote_materialization(next_materialized_json):
            collab.content_format = "blocknote_json"

    if collab.asset_kind == AssetKind.DOCUMENT_WORKSPACE.value:
        _apply_document_writeback(
            session,
            collab,
            materialized_text=materialized_text,
            materialized_json=next_materialized_json if materialized_json is not None else None,
        )
    elif (
        collab.asset_kind == AssetKind.TRANSFORM.value
        and collab.doc_key in {"source_code", "body"}
        and materialized_text is not None
    ):
        _apply_transform_writeback(session, collab, materialized_text=materialized_text)
    elif (
        collab.asset_kind == AssetKind.SPREADSHEET_WORKSPACE.value
        and collab.doc_key == "workbook"
        and next_materialized_json is not None
    ):
        _apply_spreadsheet_writeback(session, collab, materialized_json=next_materialized_json)
