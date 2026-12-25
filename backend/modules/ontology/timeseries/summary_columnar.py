"""Columnar summary wire, version 3.

Each summary is ``[window_index | null, group_index, observation_count,
timestamp_indexes, cells]``. ``group_index`` points into the shared
``groups`` table and ``cells`` is aligned with ``property_names``. A cell is:

* ``null``: the property has no aggregate for this summary;
* a bare number: one numeric observation. ``count`` and ``numeric_count`` are
  1, ``source_ref_ids`` is empty, and every other requested field is the number;
* a bare string or boolean: one non-numeric observation. ``count`` is 1,
  ``numeric_count`` is 0, ``sum``/``mean``/``min``/``max`` are null,
  ``first`` and ``last`` are the value, ``source_ref_ids`` is empty;
* the stats array in ``value_fields`` order, for everything else.

The two bare forms apply only when expanding them reproduces every requested
field exactly, so the encoding is lossless. Both decoders (the TypeScript SDK
and the reference decoder in the tests) implement the expansions above.
"""

from __future__ import annotations

import json
import math
from collections.abc import Callable, Sequence
from typing import Any

from backend.modules.ontology.timeseries.summary import HistorySummaryRequest

_NUMERIC_FIELDS = ("sum", "mean", "min", "max")
_TEXT_FIELDS = ("first", "last")
_MAX_EXACT_INTEGER = 2**53


def encode_columnar(
    items: Sequence[dict[str, Any]],
    *,
    property_names: Sequence[str],
    request: HistorySummaryRequest,
    value_fields: list[str],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    properties = list(dict.fromkeys(property_names))
    group_names = list(request.group_by)
    windows = [window.key for window in request.windows]
    window_indexes = {key: index for index, key in enumerate(windows)}
    timestamps: list[str] = []
    timestamp_indexes: dict[str, int] = {}
    groups: list[list[Any]] = []
    group_indexes: dict[str, int] = {}
    encode_cell = _cell_encoder(value_fields)

    def timestamp_index(value: Any) -> int:
        timestamp = str(value)
        index = timestamp_indexes.get(timestamp)
        if index is None:
            index = timestamp_indexes[timestamp] = len(timestamps)
            timestamps.append(timestamp)
        return index

    def group_index(group: dict[str, Any]) -> int:
        values = [group.get(name) for name in group_names]
        key = json.dumps(values, separators=(",", ":"), allow_nan=False)
        index = group_indexes.get(key)
        if index is None:
            index = group_indexes[key] = len(groups)
            groups.append(values)
        return index

    encoded_items: list[dict[str, Any]] = []
    for item in items:
        encoded_summaries = []
        for summary in item.get("summaries", []):
            window = summary.get("window")
            if windows and window not in window_indexes:
                raise ValueError("A named-window summary is missing its requested window key.")
            values = summary.get("values") or {}
            encoded_summaries.append(
                [
                    window_indexes[window] if windows else None,
                    group_index(summary.get("group") or {}),
                    summary.get("observation_count", 0),
                    [timestamp_index(value) for value in summary.get("timestamps", [])],
                    [encode_cell(values.get(name)) for name in properties],
                ]
            )
        encoded_items.append({**item, "summaries": encoded_summaries})

    return encoded_items, {
        "version": 3,
        "group_by": group_names,
        "groups": groups,
        "property_names": properties,
        "value_fields": value_fields,
        "timestamps": timestamps,
        "windows": windows,
    }


def _same_number(left: int | float, right: Any) -> bool:
    """Numeric equality that keeps 0 and -0.0 apart, as their JSON forms differ."""
    return (
        right.__class__ in (int, float)
        and left == right
        and (left != 0 or math.copysign(1.0, left) == math.copysign(1.0, right))
    )


def _cell_encoder(fields: Sequence[str]) -> Callable[[Any], Any]:
    """Build the per-cell encoder for one request's value fields."""
    position = {field: index for index, field in enumerate(fields)}
    count_at = position.get("count")
    numeric_count_at = position.get("numeric_count")
    refs_at = position.get("source_ref_ids")
    numeric_at = [position[field] for field in _NUMERIC_FIELDS if field in position]
    text_at = [position[field] for field in _TEXT_FIELDS if field in position]
    value_at = numeric_at + text_at

    def encode(stats: Any) -> Any:
        if stats.__class__ is not dict:
            return None
        row = [stats.get(field) for field in fields]
        if count_at is not None and (row[count_at].__class__ is not int or row[count_at] != 1):
            return row
        if refs_at is not None and row[refs_at] != []:
            return row
        observed = row[numeric_count_at] if numeric_count_at is not None else None
        if numeric_count_at is not None and observed.__class__ is not int:
            return row
        if not value_at:
            return 1 if observed in (None, 1) else row
        head = row[value_at[0]]
        if head.__class__ in (int, float):
            if (
                observed in (None, 1)
                and math.isfinite(head)
                and all(_same_number(head, row[index]) for index in value_at[1:])
            ):
                return _shortest(head)
            return row
        if (
            text_at
            and observed in (None, 0)
            and all(row[index] is None for index in numeric_at)
            and row[text_at[0]].__class__ in (str, bool)
            and all(
                row[index].__class__ is row[text_at[0]].__class__ and row[index] == row[text_at[0]]
                for index in text_at[1:]
            )
        ):
            return row[text_at[0]]
        return row

    return encode


def _shortest(number: int | float) -> int | float:
    """An integral float below 2**53 as an int: the same JSON number, fewer bytes."""
    if (
        number.__class__ is float
        and number.is_integer()
        and abs(number) < _MAX_EXACT_INTEGER
        and (number != 0 or math.copysign(1.0, number) > 0)
    ):
        return int(number)
    return number


__all__ = ["encode_columnar"]
