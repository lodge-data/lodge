"""HTML table extraction helpers for web corpus pages."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from bs4 import BeautifulSoup
from bs4.element import Tag

from backend.modules.web_corpus.text_cleaning import strip_nul_text

MAX_TABLES = 100
MAX_TABLE_ROWS = 5_000
MAX_TABLE_COLUMNS = 200
MAX_TABLE_CELL_CHARS = 5_000


@dataclass(frozen=True)
class ExtractedTable:
    table_id: str
    table_index: int
    columns: tuple[str, ...]
    rows: tuple[tuple[str, ...], ...]
    caption: str | None = None
    section_path: tuple[str, ...] = ()
    metadata: dict[str, Any] | None = None


def extract_tables(root: Tag | BeautifulSoup) -> tuple[ExtractedTable, ...]:
    tables: list[ExtractedTable] = []
    for tag in root.find_all("table"):
        if not isinstance(tag, Tag) or _has_table_parent(tag):
            continue
        parsed = _parse_table(tag, table_index=len(tables))
        if parsed is None:
            continue
        tables.append(parsed)
        if len(tables) >= MAX_TABLES:
            break
    return tuple(tables)


def _parse_table(tag: Tag, *, table_index: int) -> ExtractedTable | None:
    grid: list[list[str]] = []
    header_flags: list[bool] = []
    for row_tag in tag.find_all("tr"):
        if not isinstance(row_tag, Tag):
            continue
        cells: list[str] = []
        has_header_cell = False
        for cell in row_tag.find_all(["th", "td"], recursive=False):
            if not isinstance(cell, Tag):
                continue
            text = _cell_text(cell)
            colspan = _positive_int(cell.get("colspan"), default=1, maximum=20)
            if cell.name == "th":
                has_header_cell = True
            cells.extend([text] * colspan)
            if len(cells) >= MAX_TABLE_COLUMNS:
                cells = cells[:MAX_TABLE_COLUMNS]
                break
        if not cells or not any(value.strip() for value in cells):
            continue
        grid.append(cells)
        header_flags.append(has_header_cell or _is_thead_row(row_tag))
        if len(grid) >= MAX_TABLE_ROWS + 10:
            break

    if not grid:
        return None
    width = min(MAX_TABLE_COLUMNS, max(len(row) for row in grid))
    normalized = [_pad_row(row, width) for row in grid]
    header_count = _header_row_count(header_flags, normalized)
    columns = _table_columns(normalized, header_count)
    rows = tuple(
        tuple(row[: len(columns)])
        for row in normalized[header_count : header_count + MAX_TABLE_ROWS]
        if any(cell.strip() for cell in row[: len(columns)]) and not _is_section_row(row)
    )
    if len(columns) < 2 or not rows:
        return None

    caption = None
    caption_tag = tag.find("caption")
    if isinstance(caption_tag, Tag):
        caption_text = _cell_text(caption_tag)
        caption = caption_text[:512] if caption_text else None

    return ExtractedTable(
        table_id=f"web-table-{table_index}",
        table_index=table_index,
        caption=caption,
        columns=tuple(columns),
        rows=rows,
        section_path=(),
        metadata={
            "header_row_count": header_count,
            "source": "html_table",
        },
    )


def _cell_text(tag: Tag) -> str:
    text = " ".join(tag.get_text(" ", strip=True).split())
    return strip_nul_text(text)[:MAX_TABLE_CELL_CHARS]


def _positive_int(value: object, *, default: int, maximum: int) -> int:
    try:
        parsed = int(str(value))
    except (TypeError, ValueError):
        return default
    return max(1, min(maximum, parsed))


def _is_thead_row(row_tag: Tag) -> bool:
    parent = row_tag.parent
    while isinstance(parent, Tag):
        if parent.name == "thead":
            return True
        if parent.name == "table":
            return False
        parent = parent.parent
    return False


def _header_row_count(header_flags: list[bool], grid: list[list[str]]) -> int:
    if not grid:
        return 0
    count = 0
    for is_header in header_flags:
        if is_header:
            count += 1
            continue
        break
    if count:
        return count
    if len(grid) > 2 and _is_section_row(grid[0]) and _looks_like_header(grid[1], grid[2:]):
        return 2
    if len(grid) > 1 and _looks_like_header(grid[0], grid[1:]):
        return 1
    return 0


def _looks_like_header(first_row: list[str], remaining_rows: list[list[str]]) -> bool:
    if not first_row or not remaining_rows:
        return False
    nonempty = [cell for cell in first_row if cell.strip()]
    if len(nonempty) < 2:
        return False
    if _is_section_row(first_row):
        return False
    unique_ratio = len(set(nonempty)) / len(nonempty)
    if unique_ratio < 0.6:
        return False
    if sum(len(cell) for cell in nonempty) / len(nonempty) > 48:
        return False
    sample = remaining_rows[:10]
    numeric_data_cells = sum(1 for row in sample for cell in row if _looks_numeric(cell))
    non_section_rows = [row for row in sample if not _is_section_row(row)]
    mixed_length_data_rows = sum(
        1 for row in non_section_rows if any(len(cell.strip()) > 48 for cell in row)
    )
    uppercase_labels = sum(
        1
        for cell in nonempty
        if cell.upper() == cell and any(character.isalpha() for character in cell)
    )
    return (
        (numeric_data_cells > 0 or mixed_length_data_rows > 0 or uppercase_labels >= 2)
        and bool(non_section_rows)
        and not any(_looks_numeric(cell) for cell in nonempty)
    )


def _looks_numeric(value: str) -> bool:
    text = value.strip().replace(",", "").replace("%", "")
    if not text:
        return False
    try:
        float(text)
    except ValueError:
        return False
    return True


def _is_section_row(row: list[str]) -> bool:
    nonempty = [cell.strip() for cell in row if cell.strip()]
    return len(nonempty) > 1 and len(set(nonempty)) == 1


def _table_columns(grid: list[list[str]], header_count: int) -> list[str]:
    if header_count:
        raw = grid[header_count - 1]
    else:
        raw = [f"Column {index + 1}" for index in range(len(grid[0]))]
    columns: list[str] = []
    seen: dict[str, int] = {}
    for index, value in enumerate(raw):
        base = " ".join(value.split())[:256] or f"Column {index + 1}"
        count = seen.get(base, 0)
        seen[base] = count + 1
        columns.append(base if count == 0 else f"{base} {count + 1}")
    return columns


def _pad_row(row: list[str], width: int) -> list[str]:
    return [*row[:width], *([""] * max(0, width - len(row)))]


def _has_table_parent(tag: Tag) -> bool:
    parent = tag.parent
    while isinstance(parent, Tag):
        if parent.name == "table":
            return True
        parent = parent.parent
    return False


__all__ = ["ExtractedTable", "extract_tables"]
