"""Compact, self-describing wire encodings for large time-series summaries.

``compact`` (versions 1 and 2) emits one positional array per summary with a
full stats array per property. ``columnar`` (version 3, see
``summary_columnar``) dictionary-encodes group values and collapses a
single-observation cell to its bare value. A client opts in with
``wire_format="columnar"``; older clients keep asking for ``compact`` and keep
receiving versions 1 and 2 unchanged.
"""

from __future__ import annotations

from typing import Any, Sequence

from backend.core.utils.gc_pause import gc_paused
from backend.modules.ontology.timeseries.summary import HistorySummaryRequest
from backend.modules.ontology.timeseries.summary_columnar import encode_columnar

SUMMARY_VALUE_FIELDS = (
    "count",
    "numeric_count",
    "sum",
    "mean",
    "min",
    "max",
    "first",
    "last",
    "source_ref_ids",
)


def encode_summary_items(
    items: Sequence[dict[str, Any]],
    *,
    property_names: Sequence[str],
    request: HistorySummaryRequest,
) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    """Replace repeated summary objects with aligned arrays when requested.

    The format remains self-describing and lossless. Timestamps are dictionary
    encoded across the response because players on one team repeat the same
    game instants; the SDK reconstructs the ordinary public summary objects.
    """

    with gc_paused():
        return _encode(items, property_names=property_names, request=request)


def _encode(
    items: Sequence[dict[str, Any]],
    *,
    property_names: Sequence[str],
    request: HistorySummaryRequest,
) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    value_fields = list(dict.fromkeys(request.value_fields or SUMMARY_VALUE_FIELDS))

    if request.wire_format == "columnar":
        return encode_columnar(
            items, property_names=property_names, request=request, value_fields=value_fields
        )

    if request.wire_format == "objects":
        if request.value_fields is None:
            return list(items), None
        return [
            {
                **item,
                "summaries": [
                    {
                        **summary,
                        "values": {
                            name: {field: stats.get(field) for field in value_fields}
                            for name, stats in (summary.get("values") or {}).items()
                            if isinstance(stats, dict)
                        },
                    }
                    for summary in item.get("summaries", [])
                ],
            }
            for item in items
        ], None

    properties = list(dict.fromkeys(property_names))
    groups = list(request.group_by)
    windows = [window.key for window in request.windows]
    window_indexes = {key: index for index, key in enumerate(windows)}
    timestamps: list[str] = []
    timestamp_indexes: dict[str, int] = {}

    def timestamp_index(value: Any) -> int:
        timestamp = str(value)
        index = timestamp_indexes.get(timestamp)
        if index is None:
            index = len(timestamps)
            timestamp_indexes[timestamp] = index
            timestamps.append(timestamp)
        return index

    encoded_items: list[dict[str, Any]] = []
    for item in items:
        encoded_summaries = []
        for summary in item.get("summaries", []):
            values = summary.get("values") or {}
            encoded = [
                [(summary.get("group") or {}).get(name) for name in groups],
                summary.get("observation_count", 0),
                [timestamp_index(value) for value in summary.get("timestamps", [])],
                [
                    (
                        [stats.get(field) for field in value_fields]
                        if isinstance((stats := values.get(name)), dict)
                        else None
                    )
                    for name in properties
                ],
            ]
            if windows:
                window = summary.get("window")
                if window not in window_indexes:
                    raise ValueError("A named-window summary is missing its requested window key.")
                encoded.insert(0, window_indexes[window])
            encoded_summaries.append(encoded)
        encoded_items.append({**item, "summaries": encoded_summaries})

    return encoded_items, {
        "version": 2 if windows else 1,
        "group_by": groups,
        "property_names": properties,
        "value_fields": value_fields,
        "timestamps": timestamps,
        **({"windows": windows} if windows else {}),
    }


__all__ = ["SUMMARY_VALUE_FIELDS", "encode_summary_items"]
