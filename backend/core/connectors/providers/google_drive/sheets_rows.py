"""Google Sheets row addressing and reviewed-value checks."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from backend.core.calendar_dates import (
    calendar_date_iso,
    iso_date_to_sheets_serial,
    sheets_serial_to_iso_date,
)
from backend.core.connectors.writers import ConnectorWriteError

_DATE_FORMAT_TYPES = frozenset({"DATE", "DATE_TIME"})


def _cell_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    return str(value)


def _cell_number_format_type(cell: Mapping[str, Any] | None) -> str | None:
    if not isinstance(cell, Mapping):
        return None
    for key in ("effectiveFormat", "userEnteredFormat"):
        fmt = cell.get(key)
        if isinstance(fmt, Mapping):
            number_format = fmt.get("numberFormat")
            if isinstance(number_format, Mapping):
                kind = number_format.get("type")
                if isinstance(kind, str):
                    return kind
    return None


def formula_cell_reason(cell: Mapping[str, Any] | None, label: str) -> str | None:
    """Why a cell may not be overwritten because a formula produces its value."""
    if not isinstance(cell, Mapping):
        return None
    entered = cell.get("userEnteredValue")
    if isinstance(entered, Mapping) and "formulaValue" in entered:
        return f"Cell {label} contains a formula. Edit its inputs instead."
    effective = cell.get("effectiveValue")
    if not entered and isinstance(effective, Mapping) and bool(effective):
        return f"Cell {label} is filled by a formula on this sheet. Edit its inputs instead."
    return None


def _cell_date_serial(cell: Mapping[str, Any] | None) -> int | float | None:
    if _cell_number_format_type(cell) not in _DATE_FORMAT_TYPES or cell is None:
        return None
    for key in ("userEnteredValue", "effectiveValue"):
        holder = cell.get(key)
        if not isinstance(holder, Mapping):
            continue
        number = holder.get("numberValue")
        if not isinstance(number, bool) and isinstance(number, (int, float)):
            return number
    return None


def _cell_calendar_date(cell: Mapping[str, Any] | None) -> str | None:
    serial = _cell_date_serial(cell)
    return sheets_serial_to_iso_date(serial) if serial is not None else None


def cell_reported_value(shown: str, cell: Mapping[str, Any] | None) -> str:
    """Canonical ISO date for a Sheets date cell, else the cell's formatted text."""
    return _cell_calendar_date(cell) or shown


def value_for_cell(value: Any, existing: Mapping[str, Any] | None) -> Any:
    """Convert calendar dates to Sheets serial numbers for date-formatted cells."""
    if _cell_number_format_type(existing) not in _DATE_FORMAT_TYPES:
        return value
    serial = iso_date_to_sheets_serial(value)
    return serial if serial is not None else value


def entered_cell(value: Any) -> dict[str, Any]:
    """Cell data for a record value; ``None`` clears the cell."""
    if value is None:
        return {}
    if isinstance(value, bool):
        return {"userEnteredValue": {"boolValue": value}}
    if isinstance(value, (int, float)):
        return {"userEnteredValue": {"numberValue": value}}
    return {"userEnteredValue": {"stringValue": value}}


def moved_cells(
    source: Tab, target: Tab, position: int, overrides: dict[str, Any]
) -> list[dict[str, Any]]:
    """The source row laid out in the target's column order, overrides applied.

    Every source cell with content must have a same-named target column; a
    move never drops data.
    """
    row = source.rows[position]
    placed: dict[int, dict[str, Any]] = {}
    for name, index in source.columns.items():
        cell = row[index] if index < len(row) else {}
        if not cell.get("userEnteredValue"):
            continue
        placed[target.column(name)] = {
            key: cell[key] for key in ("userEnteredValue", "userEnteredFormat") if key in cell
        }
    unnamed = [
        index
        for index, cell in enumerate(row)
        if cell.get("userEnteredValue") and index not in source.columns.values()
    ]
    if unnamed:
        raise ConnectorWriteError(
            f"Row {position + 1} of {source.title!r} has values in columns without a header; "
            "a move would lose them."
        )
    for column, value in overrides.items():
        existing = source.cell(row, source.columns[column]) if column in source.columns else None
        cell_data = entered_cell(value_for_cell(value, existing))
        if existing and "userEnteredFormat" in existing:
            cell_data["userEnteredFormat"] = existing["userEnteredFormat"]
        placed[target.column(column)] = cell_data
    width = max(placed, default=-1) + 1
    return [placed.get(index, {}) for index in range(width)]


def _same_cell(shown: str, value: Any, *, cell: Mapping[str, Any] | None = None) -> bool:
    """Whether a cell as shown holds ``value``, ignoring surrounding whitespace and date formatting.

    ``Tab.keyed_row`` applies the whitespace rule to the key column.

    Values reviewed in Lodge come from synced sheet data, which drops a cell's
    leading and trailing whitespace and normalizes native Sheets date serials
    to ISO dates/midnight timestamps, so an exact string comparison would refuse
    writes to trimmed text or formatted date cells.
    """
    if shown.strip() == _cell_text(value).strip():
        return True
    expected_date = calendar_date_iso(value)
    if expected_date is None:
        return False
    if _cell_date_serial(cell) is not None:
        return _cell_calendar_date(cell) == expected_date
    return calendar_date_iso(shown) == expected_date


class Tab:
    """One tab as read: its id, header positions, and rows of cell data."""

    def __init__(self, sheet: dict[str, Any]) -> None:
        self.id = sheet["properties"]["sheetId"]
        self.title = sheet["properties"]["title"]
        data = sheet.get("data") or [{}]
        self.rows = [row.get("values") or [] for row in data[0].get("rowData") or []]
        header = self.rows[0] if self.rows else []
        names = [str(cell.get("formattedValue") or "").strip() for cell in header]
        self.columns: dict[str, int] = {}
        self.duplicates: set[str] = set()
        for index, name in enumerate(names):
            if name in self.columns:
                self.duplicates.add(name)
            elif name:
                self.columns[name] = index

    def column(self, name: str) -> int:
        name = name.strip()
        if name in self.duplicates:
            raise ConnectorWriteError(f"Tab {self.title!r} has more than one {name!r} column.")
        if name not in self.columns:
            raise ConnectorWriteError(f"Tab {self.title!r} has no {name!r} column.")
        return self.columns[name]

    def cell(self, row: list[dict[str, Any]], index: int) -> dict[str, Any] | None:
        return row[index] if index < len(row) else None

    def shown(self, row: list[dict[str, Any]], index: int) -> str:
        return str(row[index].get("formattedValue") or "") if index < len(row) else ""

    def keyed_row(self, key_column: str, key_value: Any) -> int:
        index = self.column(key_column)
        wanted = _cell_text(key_value).strip()
        matches = [
            position
            for position, row in enumerate(self.rows[1:], start=1)
            if self.shown(row, index).strip() == wanted
        ]
        if len(matches) != 1:
            raise ConnectorWriteError(
                f"Tab {self.title!r} has {len(matches)} rows where {key_column} is {wanted!r}; "
                "a row write needs exactly one.",
                status_code=409 if matches else 404,
            )
        return matches[0]

    def check_expected(
        self, position: int, expected: dict[str, Any], *, exact: bool = False
    ) -> None:
        row = self.rows[position]
        changed: dict[str, dict[str, str]] = {}
        for column, value in expected.items():
            index = self.column(column)
            shown = self.shown(row, index)
            existing = self.cell(row, index)
            matched = (
                shown == _cell_text(value) if exact else _same_cell(shown, value, cell=existing)
            )
            if not matched:
                current = shown if exact else cell_reported_value(shown, existing)
                changed[column] = {"expected": _cell_text(value), "current": current}
        if changed:
            raise ConnectorWriteError(
                f"Row {position + 1} of {self.title!r} changed after it was reviewed "
                f"({', '.join(sorted(changed))}). Review the current row, then retry.",
                status_code=409,
                response={"changed": changed},
            )
