"""Realtime materialization writeback facade."""

from __future__ import annotations

from backend.api.realtime_materialization.document import _apply_document_writeback
from backend.api.realtime_materialization.json_helpers import (
    _MAX_REALTIME_MATERIALIZED_JSON_BYTES,
    _is_blocknote_materialization,
    _normalize_realtime_materialized_json,
    _validate_materialized_json_size,
)
from backend.api.realtime_materialization.orchestration import _apply_materialized_update
from backend.api.realtime_materialization.spreadsheet import _apply_spreadsheet_writeback
from backend.api.realtime_materialization.transform import _apply_transform_writeback

__all__ = [
    "_MAX_REALTIME_MATERIALIZED_JSON_BYTES",
    "_apply_document_writeback",
    "_apply_materialized_update",
    "_apply_spreadsheet_writeback",
    "_apply_transform_writeback",
    "_is_blocknote_materialization",
    "_normalize_realtime_materialized_json",
    "_validate_materialized_json_size",
]
