"""Where each parsed row of a workbook sits in its sheet.

``parse_file_tables`` reads a worksheet the way pandas does: openpyxl yields
every row from the top of the sheet, the first one is the header, trailing
empty rows are dropped and every other row, empty or not, becomes a table row.
This module reads the same rows again, keeping each one's own sheet row number,
so a synced table row can name the exact spreadsheet row it came from.

A sheet whose row count does not come out equal to the parsed table's gets no
positions: a position that might be off by one is worse than none.
"""

from __future__ import annotations

import io
import json
import logging
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

import pandas as pd

from backend.core.connectors.providers.google_drive.sheet_tabs import SheetTab

logger = logging.getLogger(__name__)

# Recorded on a synced spreadsheet's file metadata. A file synced under an older
# format version is read again on the next sync, even when unchanged:
# v2 added per-row positions; v3 resolves Google Sheets tabs whose live titles
# differ from the Excel-sanitized worksheet names in the exported .xlsx file.
TABLE_FORMAT_VERSION = 3
TABLE_FORMAT_METADATA_KEY = "table_format"

#: Characters Excel disallows (or Google Sheets strips) in .xlsx worksheet names.
_XLSX_STRIPPED_TAB_CHARS = re.compile(r"['\\/?*\[\]:]")
_XLSX_MAX_TAB_LENGTH = 31


@dataclass(frozen=True)
class SheetRows:
    """The sheet row number of each data row, and the column the table starts at."""

    rows: tuple[int, ...]
    first_column: int
    sheet_index: int | None = field(default=None, compare=False)
    sheet_count: int | None = field(default=None, compare=False)


def _sanitize_xlsx_tab_title(title: str) -> str:
    """Approximate the worksheet title Google Sheets produces when exporting to .xlsx."""
    return _XLSX_STRIPPED_TAB_CHARS.sub("", title).strip()[:_XLSX_MAX_TAB_LENGTH].strip()


def _resolve_tab(name: str, rows: SheetRows | None, tabs: Sequence[SheetTab]) -> SheetTab | None:
    """Match an exported .xlsx worksheet name back to its live Google Sheets tab."""
    if not tabs:
        return None
    exact = [tab for tab in tabs if tab.title == name]
    if len(exact) == 1:
        return exact[0]
    sanitized = [tab for tab in tabs if _sanitize_xlsx_tab_title(tab.title) == name]
    if len(sanitized) == 1:
        return sanitized[0]
    if (
        rows is not None
        and rows.sheet_index is not None
        and rows.sheet_count == len(tabs)
        and 0 <= rows.sheet_index < len(tabs)
    ):
        return tabs[rows.sheet_index]
    return None


def _is_empty(value: Any) -> bool:
    return value is None or value == ""


def workbook_sheet_rows(data: bytes) -> dict[str, SheetRows]:
    """Each worksheet's data row numbers, by sheet title as parsed.

    Only ``.xlsx`` workbooks (what Google Sheets exports) are read; anything
    openpyxl cannot open gives no positions.
    """
    from openpyxl import load_workbook

    try:
        book = load_workbook(io.BytesIO(data), read_only=True, data_only=True, keep_links=False)
    except Exception:  # noqa: BLE001 - not an xlsx workbook; nothing to position
        return {}
    try:
        sheets: dict[str, SheetRows] = {}
        repeated: set[str] = set()
        worksheets = list(book.worksheets)
        total_sheets = len(worksheets)
        for sheet_index, sheet in enumerate(worksheets):
            sheet.reset_dimensions()
            numbers: list[int] = []
            last_with_data = -1
            previous = 0
            for row in sheet.rows:
                number = next(
                    (cell.row for cell in row if getattr(cell, "row", None) is not None),
                    previous + 1,
                )
                previous = number
                numbers.append(number)
                if any(not _is_empty(cell.value) for cell in row):
                    last_with_data = len(numbers) - 1
            numbers = numbers[: last_with_data + 1]
            # Titles are matched the way the parser names tables; two tabs that
            # only differ in surrounding spaces cannot be told apart, so neither
            # gets positions.
            title = str(sheet.title).strip() or "Sheet"
            if title in sheets:
                repeated.add(title)
            # The first row read is the header.
            sheets[title] = SheetRows(
                tuple(numbers[1:]),
                1,
                sheet_index=sheet_index,
                sheet_count=total_sheets,
            )
        return {title: rows for title, rows in sheets.items() if title not in repeated}
    finally:
        book.close()


async def sheet_tabs(provider: Any, file_info: Any) -> list[SheetTab]:
    """Each tab's live title and ``gid`` in workbook order for a native Google Sheet."""
    from backend.core.connectors.providers.google_drive.metadata import GOOGLE_SHEET_MIME

    if getattr(file_info, "provider_mime_type", None) != GOOGLE_SHEET_MIME:
        return []
    tabs_lookup = getattr(provider, "sheet_tabs", None)
    if tabs_lookup is not None:
        try:
            return list(await tabs_lookup(file_info.path))
        except Exception:  # noqa: BLE001 - tab metadata is optional during sync
            logger.warning(
                "could not read sheet tabs for spreadsheet %s", file_info.path, exc_info=True
            )
            return []
    ids_lookup = getattr(provider, "sheet_tab_ids", None)
    if ids_lookup is None:
        return []
    try:
        return [
            SheetTab(title=title, sheet_id=gid)
            for title, gid in (await ids_lookup(file_info.path)).items()
        ]
    except Exception:  # noqa: BLE001 - the tab id is the one part a sync can do without
        logger.warning("could not read tab ids for spreadsheet %s", file_info.path, exc_info=True)
        return []


async def sheet_tab_ids(provider: Any, file_info: Any) -> dict[str, int]:
    """Each tab's id by title when the file is a native Google Sheet, else nothing.

    The id is the ``gid`` a link needs to open the right tab. Failing to read
    it leaves links to the spreadsheet without a tab; the rows keep their
    positions either way.
    """
    return {tab.title: tab.sheet_id for tab in await sheet_tabs(provider, file_info)}


def sheet_position_values(
    df: pd.DataFrame,
    rows: SheetRows | None,
    sheet_id: int | None,
    *,
    row_cap: int,
    tab_title: str | None = None,
) -> list[str] | None:
    """One ``__lodge_sheet_position`` value per table row, or None when unknown.

    A table cut off at ``row_cap`` keeps the positions of the rows it has.
    """
    if rows is None:
        return None
    count = len(df)
    if len(rows.rows) != count and not (count == row_cap and len(rows.rows) > count):
        logger.warning(
            "sheet rows do not line up with the parsed table (%d vs %d); positions skipped",
            len(rows.rows),
            count,
        )
        return None
    extra = {"tab": tab_title} if tab_title else {}
    return [
        json.dumps(
            {"row": number, "col": rows.first_column, "gid": sheet_id, **extra},
            separators=(",", ":"),
        )
        for number in rows.rows[:count]
    ]


def with_sheet_positions(
    df: pd.DataFrame,
    sheet_name: str | None,
    sheets: dict[str, SheetRows],
    tab_ids: Mapping[str, int] | Sequence[SheetTab],
) -> pd.DataFrame:
    """``df`` with each row's place in its sheet, when it is known exactly."""
    from backend.core.ingestion.structured_tables import _ingest_row_cap
    from backend.core.tables.ingestion.column_schema import INTERNAL_SHEET_POSITION_COLUMN

    name = sheet_name or ""
    rows = sheets.get(name)
    if isinstance(tab_ids, Mapping):
        sheet_id: int | None = tab_ids.get(name)
        tab_title: str | None = None
    else:
        matched = _resolve_tab(name, rows, tab_ids)
        sheet_id = matched.sheet_id if matched is not None else None
        tab_title = matched.title if matched is not None and matched.title != name else None
    values = sheet_position_values(
        df, rows, sheet_id, row_cap=_ingest_row_cap(), tab_title=tab_title
    )
    return df if values is None else df.assign(**{INTERNAL_SHEET_POSITION_COLUMN: values})


__all__ = [
    "SheetRows",
    "SheetTab",
    "TABLE_FORMAT_METADATA_KEY",
    "TABLE_FORMAT_VERSION",
    "sheet_position_values",
    "sheet_tab_ids",
    "sheet_tabs",
    "with_sheet_positions",
    "workbook_sheet_rows",
]
