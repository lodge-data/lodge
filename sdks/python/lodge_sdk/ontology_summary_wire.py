"""Decode compact and columnar time-series summaries into the ordinary objects.

Mirrors ``summaryDecoder`` in the TypeScript SDK: every wire version decodes to
``{"window"?, "group", "observation_count", "timestamps", "values"}``.
"""

from __future__ import annotations

import math
from typing import Any, Callable

from lodge_sdk.ontology_validation import OntologyRequestError

_FIELDS = {"count", "numeric_count", "sum", "mean", "min", "max", "first", "last", "source_ref_ids"}
_NUMBER_FIELDS = {"sum", "mean", "min", "max"}
_COUNT_FIELDS = {"count", "numeric_count"}


def _bad(message: str) -> OntologyRequestError:
    return OntologyRequestError(f"Malformed compact ontology summary: {message}")


def _strings(value: Any, name: str) -> list[str]:
    if not isinstance(value, list) or any(not isinstance(item, str) or not item for item in value):
        raise _bad(f"{name} must be a list of strings.")
    return value


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _number(value: Any, name: str) -> int | float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise _bad(f"{name} must be a finite number.")
    return value


def _field(field: str, raw: Any) -> Any:
    if field in _COUNT_FIELDS:
        if not _is_int(raw) or raw < 0:
            raise _bad(f"{field} must be a non-negative integer.")
        return raw
    if field in _NUMBER_FIELDS:
        return None if raw is None else _number(raw, field)
    if field == "source_ref_ids":
        return list(_strings(raw, field))
    return raw


def summary_decoder(result: dict[str, Any]) -> Callable[[Any], list[dict[str, Any]]]:
    """A decoder for the ``summaries`` of one response's items."""
    schema = result.get("summary_format")
    if schema is None:
        return lambda value: list(value) if isinstance(value, list) else []
    if not isinstance(schema, dict) or schema.get("version") not in (1, 2, 3):
        raise _bad("unsupported wire format.")
    version = schema["version"]
    group_names = _strings(schema.get("group_by"), "group_by")
    properties = _strings(schema.get("property_names"), "property_names")
    fields = _strings(schema.get("value_fields"), "value_fields")
    stamps = _strings(schema.get("timestamps"), "timestamps")
    windows = _strings(schema.get("windows"), "windows") if version >= 2 else []
    groups = schema.get("groups") if version == 3 else None
    if (
        not fields
        or any(field not in _FIELDS for field in fields)
        or len(set(fields)) != len(fields)
        or len(set(properties)) != len(properties)
        or len(set(group_names)) != len(group_names)
        or (
            version == 3
            and (
                not isinstance(groups, list)
                or any(not isinstance(g, list) or len(g) != len(group_names) for g in groups)
            )
        )
    ):
        raise _bad("schema.")

    def expand_number(number: int | float) -> dict[str, Any]:
        return {
            field: 1 if field in _COUNT_FIELDS else [] if field == "source_ref_ids" else number
            for field in fields
        }

    def expand_text(text: Any) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for field in fields:
            out[field] = (
                1
                if field == "count"
                else 0
                if field == "numeric_count"
                else []
                if field == "source_ref_ids"
                else text
                if field in ("first", "last")
                else None
            )
        return out

    def stats(raw: Any) -> dict[str, Any]:
        if not isinstance(raw, list) or len(raw) != len(fields):
            raise _bad("value.")
        return {field: _field(field, item) for field, item in zip(fields, raw, strict=True)}

    def cell(raw: Any) -> dict[str, Any]:
        if isinstance(raw, (str, bool)):
            return expand_text(raw)
        if isinstance(raw, (int, float)):
            return expand_number(_number(raw, "value"))
        return stats(raw)

    def index(raw: Any, size: int, name: str) -> int:
        if not _is_int(raw) or raw < 0 or raw >= size:
            raise _bad(f"{name} index.")
        return raw

    def decode_one(raw: Any) -> dict[str, Any]:
        width = 4 if version == 1 else 5
        if not isinstance(raw, list) or len(raw) != width:
            raise _bad("summary.")
        if version == 3:
            window, group_at, observations, stamp_at, cells = raw
            group_values = groups[index(group_at, len(groups), "group")]  # type: ignore[index]
            window_key = None if window is None else windows[index(window, len(windows), "window")]
        elif version == 2:
            window, group_values, observations, stamp_at, cells = raw
            window_key = windows[index(window, len(windows), "window")]
        else:
            group_values, observations, stamp_at, cells = raw
            window_key = None
        if (
            not isinstance(group_values, list)
            or len(group_values) != len(group_names)
            or not isinstance(stamp_at, list)
            or not isinstance(cells, list)
            or len(cells) != len(properties)
        ):
            raise _bad("summary arrays.")
        if not _is_int(observations) or observations < 0:
            raise _bad("observation count.")
        decode_cell = cell if version == 3 else (lambda item: stats(item))
        return {
            **({"window": window_key} if window_key is not None else {}),
            "group": dict(zip(group_names, group_values, strict=True)),
            "observation_count": observations,
            "timestamps": [stamps[index(i, len(stamps), "timestamp")] for i in stamp_at],
            "values": {
                name: decode_cell(item)
                for name, item in zip(properties, cells, strict=True)
                if item is not None
            },
        }

    return lambda value: [decode_one(item) for item in value] if isinstance(value, list) else []


__all__ = ["summary_decoder"]
