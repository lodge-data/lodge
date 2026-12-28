"""Google Sheets ``update`` addressed by position: one row, cells by column letter.

Header addressing (``key_column``/``key_value``) needs a header in row 1 and a
column whose value is unique. Many working sheets have neither: a title row
above the headers, or no single key. Lodge's synced tables record each row's
place in the sheet (``__lodge_sheet_position``), so a value read from a sheet
can be written back to the exact cell it came from:

``{"spreadsheet_id", "sheet", "row": <1-based>, "cells": {"F": value},
"expected": {"B": "Tovin Harrel", "F": "Logged"}}``

``expected`` is required and proves the row is still the one that was read:
every listed cell must still show its value, ignoring surrounding whitespace
(``comparison: exact`` compares exactly). A sheet edited above the row, or a
cell changed since it was read, refuses the write with the changed cells and
their current values. The response names the written cells' values before the
write (``previous``), so a caller overwriting a changed cell can keep what it
replaced.
"""

from __future__ import annotations

import re
from typing import Any, Callable

from backend.core.connectors.providers.google_drive.sheets_rows import (
    _cell_text,
    _same_cell,
    cell_reported_value,
    formula_cell_reason,
    value_for_cell,
)
from backend.core.connectors.writers import ConnectorWriteError

POSITIONAL_FIELDS = frozenset(
    {"spreadsheet_id", "sheet", "sheet_id", "row", "cells", "expected", "comparison"}
)
_LETTERS = re.compile(r"^[A-Z]{1,3}$")
#: Sheets' own limits: 10 million cells, column ZZZ is far beyond any real tab.
MAX_ROW = 10_000_000


def is_positional(record: dict[str, Any]) -> bool:
    return "row" in record


def column_index(letters: str) -> int:
    """Zero-based index of a column letter (``A`` is 0, ``AA`` is 26)."""
    index = 0
    for letter in letters:
        index = index * 26 + (ord(letter) - ord("A") + 1)
    return index - 1


def column_letters(index: int) -> str:
    """The column letter of a zero-based index."""
    letters = ""
    index += 1
    while index:
        index, remainder = divmod(index - 1, 26)
        letters = chr(ord("A") + remainder) + letters
    return letters


def _letter_cells(record: dict[str, Any], key: str) -> dict[str, Any]:
    value = record.get(key)
    if not isinstance(value, dict) or not value:
        raise ConnectorWriteError(f"{key} must map column letters to values.")
    for column, cell in value.items():
        if not isinstance(column, str) or not _LETTERS.match(column):
            raise ConnectorWriteError(f"Every {key} column must be a column letter such as F.")
        if cell is not None and not isinstance(cell, (str, int, float, bool)):
            raise ConnectorWriteError(f"{key}[{column!r}] must be text, a number, or true/false.")
    return value


def validate_positional(record: dict[str, Any]) -> None:
    unknown = set(record) - POSITIONAL_FIELDS
    if unknown:
        raise ConnectorWriteError(
            f"A Google Sheets cell update does not accept {', '.join(sorted(unknown))}."
        )
    row = record.get("row")
    if not isinstance(row, int) or isinstance(row, bool) or not 1 <= row <= MAX_ROW:
        raise ConnectorWriteError("row must be the sheet row number, 1 or more.")
    _letter_cells(record, "cells")
    _letter_cells(record, "expected")
    if record.get("comparison") not in (None, "exact"):
        raise ConnectorWriteError("comparison must be exact when supplied.")


def positional_key(record: dict[str, Any]) -> str:
    return f"{record['spreadsheet_id']}:{record['sheet']}:row{record['row']}"


def _row_cells(payload: dict[str, Any], sheet: str) -> tuple[int, list[dict[str, Any]]]:
    """The tab's id and the one row's cell data, from a grid-data read."""
    for tab in payload.get("sheets") or []:
        if tab.get("properties", {}).get("title") == sheet:
            data = (tab.get("data") or [{}])[0].get("rowData") or [{}]
            return tab["properties"]["sheetId"], data[0].get("values") or []
    raise ConnectorWriteError(f"The spreadsheet has no tab named {sheet!r}.", status_code=404)


def write_positional(
    record: dict[str, Any],
    *,
    read_row: Callable[[str, int], dict[str, Any]],
    batch: Callable[[list[dict[str, Any]]], None],
    entered: Callable[[Any], dict[str, Any]],
    settle: Callable[[], None] | None = None,
) -> dict[str, Any]:
    """Check ``expected`` against the live row, then set ``cells`` in one batch.

    ``read_row(sheet, row)`` returns the spreadsheet payload with that row's grid data;
    ``batch`` sends the requests; ``entered`` turns a value into cell data.
    ``settle`` waits for checks that ran beside the read, before the row is used.
    """
    spreadsheet = record["spreadsheet_id"].strip()
    sheet = record["sheet"].strip()
    row = record["row"]
    payload = read_row(sheet, row)
    if settle is not None:
        settle()
    sheet_id, cells = _row_cells(payload, sheet)

    if record.get("sheet_id", sheet_id) != sheet_id:
        raise ConnectorWriteError(
            "The original sheet tab was replaced. Sync the table again.", status_code=409
        )

    def cell_at(letters: str) -> dict[str, Any] | None:
        index = column_index(letters)
        return cells[index] if index < len(cells) else None

    def shown(letters: str) -> str:
        existing = cell_at(letters)
        return str(existing.get("formattedValue") or "") if existing is not None else ""

    for letters in record["cells"]:
        reason = formula_cell_reason(cell_at(letters), f"{letters}{row}")
        if reason is not None:
            raise ConnectorWriteError(reason, status_code=409)

    exact = record.get("comparison") == "exact"
    changed: dict[str, dict[str, str]] = {}
    for letters, value in record["expected"].items():
        current_shown = shown(letters)
        existing = cell_at(letters)
        matched = (
            current_shown == _cell_text(value)
            if exact
            else _same_cell(current_shown, value, cell=existing)
        )
        if not matched:
            current = current_shown if exact else cell_reported_value(current_shown, existing)
            changed[letters] = {"expected": _cell_text(value), "current": current}
    if changed:
        raise ConnectorWriteError(
            f"Row {row} of {sheet!r} changed after Lodge read it "
            f"({', '.join(sorted(changed))}). Sync the table, then retry.",
            status_code=409,
            response={"changed": changed},
        )
    previous = {
        letters: (
            shown(letters) if exact else cell_reported_value(shown(letters), cell_at(letters))
        )
        for letters in record["cells"]
    }
    requests = [
        {
            "updateCells": {
                "rows": [{"values": [entered(value_for_cell(value, cell_at(letters)))]}],
                "fields": "userEnteredValue",
                "start": {
                    "sheetId": sheet_id,
                    "rowIndex": row - 1,
                    "columnIndex": column_index(letters),
                },
            }
        }
        for letters, value in sorted(record["cells"].items())
    ]
    batch(requests)
    return {"spreadsheet_id": spreadsheet, "sheet": sheet, "row": row, "previous": previous}


__all__ = [
    "POSITIONAL_FIELDS",
    "column_index",
    "column_letters",
    "is_positional",
    "positional_key",
    "validate_positional",
    "write_positional",
]
