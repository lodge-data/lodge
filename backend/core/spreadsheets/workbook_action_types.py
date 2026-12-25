"""Shared types and limits for spreadsheet workbook actions."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, TypedDict

_MAX_ACTION_SHEETS = 100
_MAX_ACTION_ROWS = 10_000
_MAX_ACTION_CELLS = 100_000
_MAX_STYLE_BYTES = 8_192
_CELL_SCALAR_TYPES = (str, int, float, bool, type(None))
_SAFE_STYLE_KEYS = {
    "bg",
    "cl",
    "ff",
    "fs",
    "bl",
    "it",
    "ul",
    "st",
    "ht",
    "vt",
    "tb",
    "tr",
    "bd",
    "n",
    "td",
    "pd",
}


class SpreadsheetActionError(ValueError):
    """Raised when a workbook action cannot be applied safely."""


class SpreadsheetReadLimitError(SpreadsheetActionError):
    """A spreadsheet reader request or response exceeds its byte budget."""


@dataclass(frozen=True)
class SpreadsheetActionResult:
    state_json: dict[str, Any]
    result: dict[str, Any]


class WorkbookRange(TypedDict):
    sheetId: str
    startRow: int
    startColumn: int
    endRow: int
    endColumn: int
