"""HTML table parsing for ``http_dataset`` snapshots."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any, TextIO

from bs4 import BeautifulSoup, Tag

from backend.core.connectors.sources.http_dataset.records import HttpDatasetDataError


def iter_html_table_rows(stream: TextIO, *, table_index: int) -> Iterator[dict[str, Any]]:
    """Yield one explicitly selected HTML table without flattening cell contents."""

    soup = BeautifulSoup(stream.read(), "lxml")
    tables = soup.find_all("table")
    if table_index >= len(tables):
        raise HttpDatasetDataError(
            f"html_table_index {table_index} is out of range for {len(tables)} tables"
        )
    table = tables[table_index]
    rows = [row for row in table.find_all("tr") if row.find_parent("table") is table]
    header_rows: list[Tag] = []
    data_rows: list[Tag] = []
    for row in rows:
        direct_cells = _row_cells(row)
        if not direct_cells:
            continue
        if any(cell.name == "th" for cell in direct_cells) and not data_rows:
            header_rows.append(row)
        elif any(cell.name == "td" for cell in direct_cells):
            data_rows.append(row)
    if not header_rows:
        raise HttpDatasetDataError("selected HTML table has no header cells")

    header_grid = _expand_html_rows(header_rows)
    width = max((len(row) for row in header_grid), default=0)
    headers: list[str] = []
    used: dict[str, int] = {}
    for column in range(width):
        parts: list[str] = []
        for header_values in header_grid:
            value = header_values[column].strip() if column < len(header_values) else ""
            if value and (not parts or parts[-1] != value):
                parts.append(value)
        base = " / ".join(parts)
        if not base:
            raise HttpDatasetDataError(f"selected HTML table column {column + 1} has no header")
        used[base] = used.get(base, 0) + 1
        headers.append(base if used[base] == 1 else f"{base}__{used[base]}")

    for row_number, values in enumerate(_expand_html_rows(data_rows), start=1):
        if len(values) != len(headers):
            raise HttpDatasetDataError(
                "selected HTML table row "
                f"{row_number} has {len(values)} cells; expected {len(headers)}"
            )
        yield dict(zip(headers, values))


def _expand_html_rows(rows: list[Tag]) -> list[list[str]]:
    """Expand row and column spans into a rectangular text grid."""

    grid: list[list[str]] = []
    active: dict[int, tuple[str, int]] = {}
    for row in rows:
        values: list[str] = []
        next_active: dict[int, tuple[str, int]] = {}
        column = 0

        def append_active_span() -> bool:
            nonlocal column
            spanning = active.get(column)
            if spanning is not None:
                value, remaining = spanning
                values.append(value)
                if remaining > 1:
                    next_active[column] = (value, remaining - 1)
                column += 1
                return True
            return False

        for cell in _row_cells(row):
            while append_active_span():
                pass
            value = cell.get_text("\n", strip=True)
            colspan = _html_span(cell, "colspan")
            rowspan = _html_span(cell, "rowspan")
            for _ in range(colspan):
                while append_active_span():
                    pass
                values.append(value)
                if rowspan > 1:
                    next_active[column] = (value, rowspan - 1)
                column += 1

        if active:
            last_active_column = max(active)
            while column <= last_active_column:
                if not append_active_span():
                    values.append("")
                    column += 1
        grid.append(values)
        active = next_active
    return grid


def _html_span(cell: Tag, attribute: str) -> int:
    raw_value = cell.get(attribute)
    if not isinstance(raw_value, str):
        return 1
    try:
        return max(1, int(raw_value))
    except ValueError:
        return 1


def _row_cells(row: Tag) -> list[Tag]:
    """Return cells owned by a row, including cells wrapped by malformed colgroups."""

    return [cell for cell in row.find_all(["th", "td"]) if cell.find_parent("tr") is row]
