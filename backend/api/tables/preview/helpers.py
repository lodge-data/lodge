"""Locator and row-shaping helpers for DataTable preview routes."""

from __future__ import annotations

import json
import sys
from typing import Any

from fastapi import HTTPException
from sqlmodel import Session, col, select

from backend.core.tables.ingestion.core import INTERNAL_ROW_ID_COLUMN, is_internal_column
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import EntityTabularContribution

PREVIEW_ROW_KEY_COLUMN = "__lodge_preview_row_key"


def _parse_preview_locator(raw: str | None) -> dict[str, Any] | None:
    if not raw:
        return None
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=400, detail="locator must be valid JSON") from exc
    if not isinstance(parsed, dict):
        raise HTTPException(status_code=400, detail="locator must be a JSON object")
    return parsed


_MAX_FOCUSED_ROWS = 500


def _focused_window(default_limit: int, locator: dict[str, Any] | None) -> tuple[int, int]:
    if locator is None:
        return 0, default_limit
    raw_indexes = locator.get("row_ids")
    if "row_ids" in locator and (
        not isinstance(raw_indexes, list)
        or not 1 <= len(raw_indexes) <= 100
        or any(_coerce_row_index(index) is None for index in raw_indexes)
    ):
        raise HTTPException(
            status_code=422, detail="row_ids must contain 1 to 100 valid row indexes"
        )
    row_indexes = _row_indexes(locator)
    index_window = None
    if row_indexes:
        start, end = min(row_indexes), max(row_indexes)
        if end - start + 1 > _MAX_FOCUSED_ROWS:
            raise HTTPException(status_code=422, detail="Requested row span exceeds 500 rows")
        index_window = (start, end - start + 1)
    row_range = locator.get("row_range")
    range_window = None
    if "row_range" in locator:
        if not isinstance(row_range, list) or len(row_range) != 2:
            raise HTTPException(status_code=422, detail="row_range must contain two row indexes")
        range_start = _coerce_row_index(row_range[0])
        range_end = _coerce_row_index(row_range[1])
        if range_start is None or range_end is None or range_end < range_start:
            raise HTTPException(
                status_code=422, detail="row_range must contain ordered row indexes"
            )
        if range_end - range_start + 1 > _MAX_FOCUSED_ROWS:
            raise HTTPException(status_code=422, detail="Requested row span exceeds 500 rows")
        range_window = (range_start, range_end - range_start + 1)
    if _row_key(locator):
        return 0, _MAX_FOCUSED_ROWS
    if index_window is not None:
        return index_window
    if range_window is not None:
        return range_window
    return 0, default_limit


def _rows_for_locator(
    rows: list[dict[str, Any]],
    locator: dict[str, Any] | None,
    *,
    offset: int = 0,
) -> list[dict[str, Any]]:
    if locator is None:
        return rows
    row_key = _row_key(locator)
    if row_key:
        matched = [
            row
            for row in rows
            if str(row.get(INTERNAL_ROW_ID_COLUMN, "")) == row_key
            or str(row.get("row_id", "")) == row_key
            or str(row.get("id", "")) == row_key
        ]
        if matched:
            return matched[:5]
        return []
    row_indexes = _row_indexes(locator)
    if row_indexes:
        return [rows[index - offset] for index in row_indexes if 0 <= index - offset < len(rows)]
    row_range = locator.get("row_range")
    if isinstance(row_range, list) and len(row_range) == 2:
        start = _coerce_row_index(row_range[0])
        end = _coerce_row_index(row_range[1])
        if start is not None and end is not None and end >= start:
            return rows[max(0, start - offset) : min(end + 1 - offset, len(rows))]
    return rows[:5]


def _contribution_rows_for_locator(
    session: Session,
    dt: DataTable,
    locator: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    """Resolve ontology row-key locators that do not exist in the raw table."""
    row_key = _row_key(locator or {})
    if not row_key:
        return []
    stmt = (
        select(EntityTabularContribution)
        .where(col(EntityTabularContribution.datatable_id) == dt.id)
        .where(col(EntityTabularContribution.row_key) == row_key)
        .where(col(EntityTabularContribution.project_id) == dt.project_id)
        .order_by(col(EntityTabularContribution.updated_at).desc())
        .limit(5)
    )
    if dt.tenant_id is None:
        stmt = stmt.where(col(EntityTabularContribution.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(EntityTabularContribution.tenant_id) == dt.tenant_id)
    rows: list[dict[str, Any]] = []
    for contribution in session.scalars(stmt).all():
        row = dict(contribution.source_columns or {})
        row[PREVIEW_ROW_KEY_COLUMN] = contribution.row_key
        for key, value in (contribution.identity_values or {}).items():
            row.setdefault(str(key), value)
        rows.append(row)
    return rows


def _governed_contribution_rows_for_locator(
    session: Session,
    dt: DataTable,
    locator: dict[str, Any] | None,
    visible_rows: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Resolve a source identity only through rows and columns visible to the reader."""
    from backend.api.tables.preview.locate import source_row_identity
    from backend.modules.ontology.tabular_mapping.common import _json_safe_scalar

    row_key = _row_key(locator or {})
    if not row_key:
        return []
    identity = source_row_identity(session, dt, row_key)
    return [
        {**row, PREVIEW_ROW_KEY_COLUMN: row_key}
        for row in visible_rows
        if all(
            key in row and _json_safe_scalar(row[key]) == value for key, value in identity.items()
        )
    ][:5]


def _located_rows_for_locator(
    session: Session,
    dt: DataTable,
    locator: dict[str, Any] | None,
    *,
    transaction_id: Any,
) -> list[dict[str, Any]]:
    """Find a row-key source anywhere in the table, not only in the first window.

    The source-row locator streams only the identity columns to find the
    row's position. The row itself is then read through the reader's own row
    and column rules and matched on the same identity, so a reader never sees
    a row the governed preview would hide.
    """
    from backend.api.tables.preview.locate import locate_source_row
    from backend.core.tables.storage.tiered_read import read_rows

    row_key = _row_key(locator or {})
    if not row_key:
        return []
    position = locate_source_row(session, dt, row_key=row_key, transaction_id=transaction_id)
    start = position["first_row_index"]
    if start is None:
        return []
    window = read_rows(
        session,
        dt,
        limit=1,
        offset=start,
        transaction_id=transaction_id,
        include_internal_columns=True,
    ).rows
    return _governed_contribution_rows_for_locator(session, dt, locator, window)


def _visible_columns_for_rows(
    columns: list[str],
    rows: list[dict[str, Any]],
) -> list[str]:
    if rows:
        row_keys = {str(key) for row in rows for key in row}
        ordered = [
            column for column in columns if column in row_keys and not is_internal_column(column)
        ]
        extras = [
            str(key) for key in row_keys if key not in ordered and not is_internal_column(str(key))
        ]
        if ordered or extras:
            return [*ordered, *sorted(extras)]
    visible = [column for column in columns if not is_internal_column(column)]
    if visible:
        return visible
    seen: set[str] = set()
    derived: list[str] = []
    for row in rows:
        for key in row:
            if key in seen or is_internal_column(str(key)):
                continue
            seen.add(key)
            derived.append(str(key))
    return derived


def _row_indexes(locator: dict[str, Any]) -> list[int]:
    values = locator.get("row_ids")
    if not isinstance(values, list):
        return []
    indexes: list[int] = []
    for value in values:
        coerced = _coerce_row_index(value)
        if coerced is not None:
            indexes.append(coerced)
    return indexes


def _coerce_row_index(value: Any) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= sys.maxsize - 500:
        return value
    return None


def _row_key(locator: dict[str, Any]) -> str | None:
    cell = locator.get("cell")
    if isinstance(cell, dict):
        for key in ("row_key", "row_id"):
            value = cell.get(key)
            if isinstance(value, str) and value:
                return value
    for key in ("row_key", "row_id"):
        value = locator.get(key)
        if isinstance(value, str) and value:
            return value
    return None


def _preview_row(row: dict[str, Any], locator: dict[str, Any] | None) -> dict[str, Any]:
    preview = {k: v for k, v in row.items() if not is_internal_column(str(k))}
    row_key = str(row.get(PREVIEW_ROW_KEY_COLUMN) or "")
    if row_key:
        preview[PREVIEW_ROW_KEY_COLUMN] = row_key
    return preview


__all__ = [
    "PREVIEW_ROW_KEY_COLUMN",
    "_contribution_rows_for_locator",
    "_focused_window",
    "_parse_preview_locator",
    "_preview_row",
    "_rows_for_locator",
    "_visible_columns_for_rows",
]
