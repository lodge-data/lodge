"""Metadata, style, and grid-shift helpers for spreadsheet workbook actions."""

from __future__ import annotations

import hashlib
import json
import math
import re
from typing import Any

from backend.core.spreadsheets.workbook import (
    DEFAULT_WORKSHEET_COLUMN_COUNT,
    DEFAULT_WORKSHEET_ROW_COUNT,
)
from backend.core.spreadsheets.workbook_action_range_helpers import (
    _cell_data,
    _index,
    _iter_range,
    _row,
    _sheet,
)
from backend.core.spreadsheets.workbook_action_types import (
    _CELL_SCALAR_TYPES,
    _MAX_STYLE_BYTES,
    _SAFE_STYLE_KEYS,
    SpreadsheetActionError,
)


def _store_style(state: dict[str, Any], raw_style: Any) -> str:
    style = _sanitize_style(raw_style)
    encoded = json.dumps(style, sort_keys=True, separators=(",", ":"))
    digest = hashlib.sha1(encoded.encode("utf-8"), usedforsecurity=False).hexdigest()
    style_id = f"style_{digest[:12]}"
    styles = dict(state.get("styles") or {})
    styles[style_id] = style
    state["styles"] = styles
    return style_id


def _sanitize_style(raw_style: Any) -> dict[str, Any]:
    if not isinstance(raw_style, dict) or not raw_style:
        raise SpreadsheetActionError("style must be a non-empty object")
    style = {str(key): value for key, value in raw_style.items() if str(key) in _SAFE_STYLE_KEYS}
    if not style:
        raise SpreadsheetActionError("style has no supported keys")
    return _json_safe(style, "style", max_bytes=_MAX_STYLE_BYTES)


def _json_safe(value: Any, label: str, *, max_bytes: int) -> Any:
    def walk(item: Any, depth: int = 0) -> Any:
        if depth > 8:
            raise SpreadsheetActionError(f"{label} is too deeply nested")
        if isinstance(item, _CELL_SCALAR_TYPES):
            return item
        if isinstance(item, list):
            return [walk(child, depth + 1) for child in item[:500]]
        if isinstance(item, dict):
            out = {}
            for key, child in item.items():
                key_str = str(key)
                if key_str.startswith("__"):
                    raise SpreadsheetActionError(f"{label} contains unsafe key {key_str!r}")
                out[key_str] = walk(child, depth + 1)
            return out
        raise SpreadsheetActionError(f"{label} contains unsupported value")

    safe = walk(value)
    encoded = json.dumps(safe, separators=(",", ":"), sort_keys=True)
    if len(encoded.encode("utf-8")) > max_bytes:
        raise SpreadsheetActionError(f"{label} exceeds {max_bytes} bytes")
    return safe


def _sanitize_chart_spec(raw_spec: Any) -> dict[str, Any]:
    spec = _json_safe(raw_spec, "spec", max_bytes=128_000)
    if not isinstance(spec, dict):
        raise SpreadsheetActionError("chart spec must be an object")

    def reject_external_data(value: Any) -> None:
        if isinstance(value, list):
            for item in value:
                reject_external_data(item)
            return
        if not isinstance(value, dict):
            return
        for key, child in value.items():
            if key.lower() in {"url", "href"}:
                raise SpreadsheetActionError(
                    "chart specs must embed data values; external URLs are not allowed"
                )
            reject_external_data(child)

    reject_external_data(spec)
    return spec


def _lodge_meta(state: dict[str, Any]) -> dict[str, Any]:
    custom = state.get("custom")
    if not isinstance(custom, dict):
        custom = {}
        state["custom"] = custom
    lodge = custom.get("lodge")
    if not isinstance(lodge, dict):
        lodge = {}
        custom["lodge"] = lodge
    return lodge


def _bump_state_version(state: dict[str, Any]) -> int:
    lodge = _lodge_meta(state)
    current = lodge.get("state_version")
    version = int(current) + 1 if isinstance(current, int) else 1
    lodge["state_version"] = version
    return version


def _remove_lodge_sheet_refs(state: dict[str, Any], sheet_id: str) -> None:
    meta = _lodge_meta(state)
    for key in (
        "charts",
        "filters",
        "conditional_formats",
        "data_validations",
        "technical_indicators",
    ):
        if isinstance(meta.get(key), list):
            meta[key] = [
                item
                for item in meta[key]
                if not isinstance(item, dict) or item.get("sheet_id") != sheet_id
            ]
    if isinstance(meta.get("pivots"), list):
        meta["pivots"] = [
            item
            for item in meta["pivots"]
            if not isinstance(item, dict)
            or (item.get("sheet_id") != sheet_id and item.get("source_sheet_id") != sheet_id)
        ]


def _unique_sheet_id(sheets: dict[str, Any], name: str) -> str:
    base = re.sub(r"[^A-Za-z0-9_]+", "_", name.strip().lower()).strip("_") or "sheet"
    candidate = base
    index = 2
    while candidate in sheets:
        candidate = f"{base}_{index}"
        index += 1
    return candidate


def _unique_sheet_name(sheets: dict[str, Any], name: str) -> str:
    existing = {str(sheet.get("name")) for sheet in sheets.values() if isinstance(sheet, dict)}
    if name not in existing:
        return name
    index = 2
    while f"{name} {index}" in existing:
        index += 1
    return f"{name} {index}"


def _shift_rows(
    cell_data: dict[str, Any], index: int, count: int, *, inserting: bool
) -> dict[str, Any]:
    shifted: dict[str, Any] = {}
    for row_key, row in cell_data.items():
        row_idx = _index(row_key, "row")
        if inserting:
            next_idx = row_idx + count if row_idx >= index else row_idx
        else:
            if index <= row_idx < index + count:
                continue
            next_idx = row_idx - count if row_idx >= index + count else row_idx
        if next_idx < DEFAULT_WORKSHEET_ROW_COUNT:
            shifted[str(next_idx)] = row
    return shifted


def _shift_columns(
    cell_data: dict[str, Any], index: int, count: int, *, inserting: bool
) -> dict[str, Any]:
    shifted_rows: dict[str, Any] = {}
    for row_key, row in cell_data.items():
        if not isinstance(row, dict):
            continue
        shifted_row: dict[str, Any] = {}
        for col_key, cell in row.items():
            col_idx = _index(col_key, "column")
            if inserting:
                next_idx = col_idx + count if col_idx >= index else col_idx
            else:
                if index <= col_idx < index + count:
                    continue
                next_idx = col_idx - count if col_idx >= index + count else col_idx
            if next_idx < DEFAULT_WORKSHEET_COLUMN_COUNT:
                shifted_row[str(next_idx)] = cell
        if shifted_row:
            shifted_rows[row_key] = shifted_row
    return shifted_rows


def _shift_indexed_dict(value: Any, index: int, count: int, inserting: bool) -> dict[str, Any]:
    if not isinstance(value, dict):
        return {}
    out: dict[str, Any] = {}
    for key, item in value.items():
        item_idx = _index(key, "index")
        if inserting:
            next_idx = item_idx + count if item_idx >= index else item_idx
        else:
            if index <= item_idx < index + count:
                continue
            next_idx = item_idx - count if item_idx >= index + count else item_idx
        out[str(next_idx)] = item
    return out


def _shift_ranges(
    value: Any, axis: str, index: int, count: int, inserting: bool
) -> list[dict[str, Any]]:
    ranges = [item for item in value or [] if isinstance(item, dict)]
    start_key = "startRow" if axis == "row" else "startColumn"
    end_key = "endRow" if axis == "row" else "endColumn"
    shifted = []
    for item in ranges:
        start = _index(item.get(start_key, 0), start_key)
        end = _index(item.get(end_key, start), end_key)
        next_item = dict(item)
        if inserting:
            if start >= index:
                next_item[start_key] = start + count
                next_item[end_key] = end + count
            elif start < index <= end:
                next_item[end_key] = end + count
            shifted.append(next_item)
        else:
            if end < index:
                shifted.append(next_item)
            elif start >= index + count:
                next_item[start_key] = start - count
                next_item[end_key] = end - count
                shifted.append(next_item)
    return shifted


def _ranges_intersect(left: dict[str, Any], right: dict[str, Any]) -> bool:
    return (
        int(left.get("startRow", 0)) <= int(right.get("endRow", 0))
        and int(left.get("endRow", 0)) >= int(right.get("startRow", 0))
        and int(left.get("startColumn", 0)) <= int(right.get("endColumn", 0))
        and int(left.get("endColumn", 0)) >= int(right.get("startColumn", 0))
    )


def _sort_value(cell: Any) -> tuple[int, Any]:
    value = _cell_display_value(cell)
    if value is None:
        return (1, "")
    if isinstance(value, (int, float)):
        return (0, value)
    return (0, str(value).lower())


def _cell_display_value(cell: Any) -> Any:
    if isinstance(cell, dict):
        return cell.get("v")
    return None


def _apply_conditional_style(state: dict[str, Any], rule: dict[str, Any]) -> int:
    sheet = _sheet(state, str(rule["sheet_id"]))
    range_spec = rule["range"]
    cell_data = _cell_data(sheet)
    applied = 0
    for row_idx, col_idx in _iter_range(range_spec):
        row = _row(cell_data, row_idx)
        cell = dict(row.get(str(col_idx)) or {})
        if _conditional_matches(_cell_display_value(cell), rule):
            cell["s"] = rule["style_id"]
            row[str(col_idx)] = cell
            cell_data[str(row_idx)] = row
            applied += 1
    sheet["cellData"] = cell_data
    return applied


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    return parsed if math.isfinite(parsed) else None


def _conditional_matches(value: Any, rule: dict[str, Any]) -> bool:
    kind = str(rule.get("kind") or "")
    target = rule.get("value")
    number = _number(value)
    target_number = _number(target)
    if kind in {"greater_than", "gt"}:
        return number is not None and target_number is not None and number > target_number
    if kind in {"greater_than_or_equal", "gte"}:
        return number is not None and target_number is not None and number >= target_number
    if kind in {"less_than", "lt"}:
        return number is not None and target_number is not None and number < target_number
    if kind in {"less_than_or_equal", "lte"}:
        return number is not None and target_number is not None and number <= target_number
    if kind in {"equal", "eq"}:
        return value == target
    if kind == "not_empty":
        return value not in (None, "")
    if kind == "text_contains":
        return str(target).lower() in str(value).lower()
    return False
