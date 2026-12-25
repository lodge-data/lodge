"""The input rows each row of a transform output was built from, as stored.

Every transform output carries the internal ``__lodge_row_sources`` column.
A row's value is either ``{"n": count, "rows": [[table, snapshot, row], ...]}``
naming the input table, the input snapshot that was read and the input row's
``__row_id``, or ``{"untraced": reason}`` when the producer could not say. An
input row stored without a ``__row_id`` cannot be named; such rows are counted
per input table in ``"unnamed": {table: count}``.

SQL transforms are traced by Lodge (see ``sql/row_sources.py``). Python code
can name its own sources: a returned ``__lodge_row_sources`` column holding,
per row, a list of ``{"input": "<input name>", "row_id": "<__row_id>"}`` is
bound here to the snapshots the run actually read.
"""

from __future__ import annotations

import json
import logging
import uuid
from collections.abc import Iterable, Mapping
from typing import Any

import pandas as pd

from backend.core.tables.ingestion.column_schema import (
    INTERNAL_ROW_SOURCES_COLUMN,
    INTERNAL_SHEET_POSITION_COLUMN,
)

logger = logging.getLogger(__name__)

# References kept per output row. A row folded from more rows keeps the count
# of all of them, so a reader is told how many are not listed.
MAX_REFS_PER_ROW = 1_000
# The longest row id the row-origin route accepts; a longer one could never be followed.
MAX_ROW_ID_LENGTH = 128

Snapshot = tuple[uuid.UUID, "uuid.UUID | None"]


def encode_row_sources(refs: Iterable[tuple[uuid.UUID, uuid.UUID | None, str]]) -> str:
    """One row's references as stored, each named once, in first-seen order.

    A reference with an empty row id is an input row without an id: it is
    counted for its table, not listed.
    """
    seen: dict[tuple[str, str | None, str], None] = {}
    unnamed: dict[str, int] = {}
    for table_id, transaction_id, row_id in refs:
        if not row_id:
            unnamed[str(table_id)] = unnamed.get(str(table_id), 0) + 1
            continue
        seen[(str(table_id), str(transaction_id) if transaction_id else None, str(row_id))] = None
    rows = [list(key) for key in seen]
    stored: dict[str, Any] = {"n": len(rows), "rows": rows[:MAX_REFS_PER_ROW]}
    if unnamed:
        stored["unnamed"] = unnamed
    return json.dumps(stored, separators=(",", ":"))


def untraced_row_sources(reason: str) -> str:
    """What a row stores when its sources could not be traced."""
    return json.dumps({"untraced": reason}, separators=(",", ":"))


def with_row_sources(df: pd.DataFrame, values: list[str]) -> pd.DataFrame:
    """``df`` carrying this run's row sources and nothing an input passed through.

    An input's own ``__lodge_row_sources`` or ``__lodge_sheet_position``
    reaches the output through ``SELECT *`` or a copied record; it describes
    the input row, not this one, so it is replaced or dropped.
    """
    if len(values) != len(df):
        raise ValueError("row sources must name one value per output row")
    out = without_row_provenance(df)
    out[INTERNAL_ROW_SOURCES_COLUMN] = values
    return out


def without_row_provenance(df: pd.DataFrame) -> pd.DataFrame:
    """``df`` without the row provenance columns a producer or input put on it."""
    return df.drop(
        columns=[
            column
            for column in (INTERNAL_ROW_SOURCES_COLUMN, INTERNAL_SHEET_POSITION_COLUMN)
            if column in df.columns
        ]
    )


def _python_refs(value: Any, snapshots: Mapping[str, Snapshot]) -> list[tuple[Any, ...]] | None:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return None
    tolist = getattr(value, "tolist", None)
    if callable(tolist):
        value = tolist()
    if value is None:
        return []
    if not isinstance(value, list):
        return None
    refs: list[tuple[Any, ...]] = []
    for item in value:
        if not isinstance(item, Mapping):
            return None
        snapshot = snapshots.get(str(item.get("input")))
        row_id = item.get("row_id")
        if snapshot is None or not isinstance(row_id, str):
            return None
        if not row_id or len(row_id) > MAX_ROW_ID_LENGTH:
            return None
        refs.append((snapshot[0], snapshot[1], row_id))
    return refs


def _recorded_for_an_input(value: Any) -> bool:
    """Whether ``value`` is a row's stored sources, which Lodge writes as a JSON
    object, rather than a list the code wrote."""
    if not isinstance(value, str):
        return False
    try:
        return isinstance(json.loads(value), dict)
    except ValueError:
        return False


def python_row_sources(df: pd.DataFrame, snapshots: Mapping[str, Snapshot]) -> list[str]:
    """Each output row's sources as the Python code named them.

    Without the column the run is recorded as untraced, and so is a column the
    code only copied from an input: those values name the input row's own
    sources, not this row's. A reference to an input the run did not read, or
    one without a row id, makes the whole column untraced: a trail that names
    the wrong row is worse than none.
    """
    column = df.get(INTERNAL_ROW_SOURCES_COLUMN)
    if column is None or (
        len(column) > 0 and all(_recorded_for_an_input(value) for value in column)
    ):
        return [untraced_row_sources("python")] * len(df)
    encoded: list[str] = []
    for value in column:
        refs = _python_refs(value, snapshots)
        if refs is None:
            logger.warning("python transform named a row source it did not read; untraced")
            return [untraced_row_sources("python_invalid")] * len(df)
        encoded.append(encode_row_sources(refs))
    return encoded


__all__ = [
    "MAX_REFS_PER_ROW",
    "MAX_ROW_ID_LENGTH",
    "encode_row_sources",
    "python_row_sources",
    "untraced_row_sources",
    "with_row_sources",
    "without_row_provenance",
]
