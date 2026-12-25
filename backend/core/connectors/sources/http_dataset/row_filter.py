"""Row filtering for ``http_dataset``: keep only rows whose column matches.

Bulk public files are published whole -- every node, every region, every
series -- while a project usually needs a small, known slice. Filtering at
parse time keeps the rest from ever being written to the table, instead of
materializing everything and deleting most of it afterwards.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Optional

from backend.core.connectors.sources.http_dataset.records import HttpDatasetDataError

# Bounds a tenant-authored pattern and value list; both run once per source row.
MAX_PATTERN_LENGTH = 500
MAX_FILTER_VALUES = 10_000
_COLUMN_PREVIEW_LIMIT = 40


class RowFilterConfigError(ValueError):
    """Raised for a ``row_filter`` block that cannot be applied."""


@dataclass(frozen=True)
class RowFilter:
    column: str
    pattern: Optional[re.Pattern[str]] = None
    values: Optional[frozenset[str]] = None

    def require_column(self, row: dict[str, Any]) -> None:
        """Fail on the first row if the filter names a column the data lacks.

        Without this a misspelled column would silently filter every row out,
        and an empty table looks exactly like a quiet day upstream.
        """
        if self.column in row:
            return
        columns = [str(key) for key in row]
        shown = ", ".join(columns[:_COLUMN_PREVIEW_LIMIT])
        if len(columns) > _COLUMN_PREVIEW_LIMIT:
            shown += f" (+{len(columns) - _COLUMN_PREVIEW_LIMIT} more)"
        raise HttpDatasetDataError(
            f"row_filter.column {self.column!r} is not a column of this dataset; "
            f"available columns: {shown or '(none)'}"
        )

    def keeps(self, row: dict[str, Any]) -> bool:
        raw = row.get(self.column)
        value = "" if raw is None else raw if isinstance(raw, str) else str(raw)
        if self.values is not None:
            return value in self.values
        return self.pattern is not None and self.pattern.fullmatch(value) is not None

    def fingerprint(self) -> dict[str, Any]:
        return {
            "column": self.column,
            "pattern": self.pattern.pattern if self.pattern is not None else None,
            "values": sorted(self.values) if self.values is not None else None,
        }


def parse_row_filter(raw: Any) -> Optional[RowFilter]:
    """Build a :class:`RowFilter` from the ``row_filter`` config block."""
    if raw in (None, "", {}):
        return None
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise RowFilterConfigError(f"row_filter is not valid JSON: {exc}") from exc
    if not isinstance(raw, dict):
        raise RowFilterConfigError("row_filter must be a JSON object")
    unknown = sorted(set(raw) - {"column", "pattern", "values"})
    if unknown:
        raise RowFilterConfigError(f"row_filter has unknown fields: {', '.join(unknown)}")
    column = raw.get("column")
    if not isinstance(column, str) or not column.strip():
        raise RowFilterConfigError("row_filter.column is required")
    has_pattern = raw.get("pattern") is not None
    has_values = raw.get("values") is not None
    if has_pattern == has_values:
        raise RowFilterConfigError("row_filter needs exactly one of pattern or values")
    if has_values:
        values = raw["values"]
        if (
            not isinstance(values, list)
            or not values
            or any(not isinstance(value, str) for value in values)
        ):
            raise RowFilterConfigError("row_filter.values must be a non-empty array of strings")
        if len(values) > MAX_FILTER_VALUES:
            raise RowFilterConfigError(
                f"row_filter.values holds {len(values)} entries, above the limit of "
                f"{MAX_FILTER_VALUES}"
            )
        return RowFilter(column=column.strip(), values=frozenset(values))
    pattern = raw["pattern"]
    if not isinstance(pattern, str) or not pattern:
        raise RowFilterConfigError("row_filter.pattern must be a non-empty string")
    if len(pattern) > MAX_PATTERN_LENGTH:
        raise RowFilterConfigError(
            f"row_filter.pattern is longer than {MAX_PATTERN_LENGTH} characters"
        )
    try:
        compiled = re.compile(pattern)
    except re.error as exc:
        raise RowFilterConfigError(f"row_filter.pattern is not a valid regex: {exc}") from exc
    return RowFilter(column=column.strip(), pattern=compiled)


__all__ = ["RowFilter", "RowFilterConfigError", "parse_row_filter"]
