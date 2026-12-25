"""Locator matching for provenance coverage units."""

from __future__ import annotations

from backend.api.asset_provenance_coverage.models import Coverage


def covered_units(coverage: Coverage, locator: dict | None) -> set[str]:
    if not coverage.enabled:
        return set()
    if not locator:
        return set(coverage.all_units)
    match coverage.unit:
        case "paragraph":
            return _covered_document_units(coverage.all_units, locator)
        case "cell":
            return _covered_spreadsheet_units(coverage.all_units, locator)
        case "network":
            return _covered_prefixed_units(coverage.all_units, locator, "entity_id", "entity")
        case "transform":
            return _covered_transform_units(coverage.all_units, locator)
        case _:
            return set()


def _covered_document_units(all_units: frozenset[str], locator: dict) -> set[str]:
    paragraph_id = locator.get("paragraph_id")
    if isinstance(paragraph_id, int):
        paragraph_matches = {
            unit for unit in all_units if unit.startswith(f"paragraph:{paragraph_id}:")
        }
        if paragraph_matches:
            return paragraph_matches
    start = locator.get("start_offset")
    end = locator.get("end_offset")
    if isinstance(start, int) and isinstance(end, int):
        span_matches: set[str] = set()
        for unit in all_units:
            try:
                _label, _index, raw_start, raw_end = unit.split(":", 3)
                unit_start = int(raw_start)
                unit_end = int(raw_end)
            except ValueError:
                continue
            if start < unit_end and end > unit_start:
                span_matches.add(unit)
        if span_matches:
            return span_matches
    return set()


def _covered_spreadsheet_units(all_units: frozenset[str], locator: dict) -> set[str]:
    sheet = locator.get("sheet")
    sheet_name = sheet if isinstance(sheet, str) and sheet else None
    cells = locator.get("cell_addresses")
    if isinstance(cells, list):
        matched = {
            f"{sheet_name or unit_sheet}:{cell}"
            for cell in cells
            if isinstance(cell, str)
            for unit_sheet in _matching_sheets(all_units, sheet_name)
        }
        return matched & set(all_units)
    range_label = locator.get("range")
    if isinstance(range_label, str):
        matched = {
            unit
            for unit in all_units
            if (sheet_name is None or unit.startswith(f"{sheet_name}:"))
            and _cell_in_range(unit.split(":", 1)[1], range_label)
        }
        if matched:
            return matched
    if sheet_name is not None:
        return {unit for unit in all_units if unit.startswith(f"{sheet_name}:")}
    return set()


def _covered_prefixed_units(
    all_units: frozenset[str], locator: dict, locator_key: str, unit_prefix: str
) -> set[str]:
    value = locator.get(locator_key)
    if value is not None:
        return {f"{unit_prefix}:{value}"} & set(all_units)
    return set()


def _covered_transform_units(all_units: frozenset[str], locator: dict) -> set[str]:
    for key, prefix in (("step", "step"), ("input_name", "input"), ("output_name", "output")):
        value = locator.get(key)
        if isinstance(value, str):
            return {f"{prefix}:{value}"} & set(all_units)
    return set()


def _matching_sheets(all_units: frozenset[str], sheet_name: str | None) -> set[str]:
    sheets = {unit.split(":", 1)[0] for unit in all_units}
    return sheets if sheet_name is None else {sheet_name}


def _cell_in_range(cell: str, range_label: str) -> bool:
    parts = range_label.split(":")
    if len(parts) != 2:
        return cell == range_label
    parsed_cell = _parse_cell(cell)
    start = _parse_cell(parts[0])
    end = _parse_cell(parts[1])
    if parsed_cell is None or start is None or end is None:
        return False
    row, col = parsed_cell
    start_row, start_col = start
    end_row, end_col = end
    return min(start_row, end_row) <= row <= max(start_row, end_row) and min(
        start_col, end_col
    ) <= col <= max(start_col, end_col)


def _parse_cell(cell: str) -> tuple[int, int] | None:
    letters = ""
    digits = ""
    for ch in cell:
        if ch.isalpha():
            letters += ch.upper()
        elif ch.isdigit():
            digits += ch
        else:
            return None
    if not letters or not digits:
        return None
    col = 0
    for ch in letters:
        col = col * 26 + (ord(ch) - 64)
    return int(digits) - 1, col - 1


__all__ = ["covered_units"]
