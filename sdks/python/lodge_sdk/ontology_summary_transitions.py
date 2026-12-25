"""Client-side shape checks for ``history_summary.projection.transitions``.

Types and option names are checked before a request is sent. The server
validates the rest (the dimension is a ``group_by`` property, every named
property is requested, windows are in order) and answers 422 with the reason.
"""

from __future__ import annotations

import math
from typing import Any

from lodge_sdk.ontology_validation import OntologyRequestError, _strings, _text

_OPTIONS = {"dimension", "sequence", "values", "order_by", "count_by", "rows", "limit", "cursor"}
_BOUNDS = ("gt", "gte", "lt", "lte")


def normalize_transitions(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict) or set(value) - _OPTIONS:
        raise OntologyRequestError("transitions contains unsupported options.")
    dimension = _text(value.get("dimension"), "transitions.dimension")
    if not dimension:
        raise OntologyRequestError("transitions.dimension is required.")
    result: dict[str, Any] = {
        "dimension": dimension,
        "values": _strings(value.get("values"), "transitions.values"),
        "count_by": [
            _count_by(item, index) for index, item in enumerate(value.get("count_by") or [])
        ],
    }
    if value.get("sequence") is not None:
        sequence = value["sequence"]
        if not isinstance(sequence, dict) or set(sequence) != {"start", "end"}:
            raise OntologyRequestError("transitions.sequence must contain start and end.")
        result["sequence"] = {
            "start": _required(sequence.get("start"), "transitions.sequence.start"),
            "end": _required(sequence.get("end"), "transitions.sequence.end"),
        }
    if "order_by" in value:
        if value["order_by"] not in {"start", "end"}:
            raise OntologyRequestError("transitions.order_by must be start or end.")
        result["order_by"] = value["order_by"]
    if "rows" in value:
        if value["rows"] not in {"none", "moves", "all"}:
            raise OntologyRequestError("transitions.rows must be none, moves, or all.")
        result["rows"] = value["rows"]
    if "limit" in value:
        limit = value["limit"]
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 25_000:
            raise OntologyRequestError("transitions.limit must be an integer from 1 to 25000.")
        result["limit"] = limit
    if value.get("cursor") is not None:
        result["cursor"] = _required(value["cursor"], "transitions.cursor")
    return result


def _count_by(value: Any, index: int) -> dict[str, Any]:
    name = f"transitions.count_by[{index}]"
    if not isinstance(value, dict) or set(value) - {"field", "bins", "change"}:
        raise OntologyRequestError(f"{name} contains unsupported options.")
    item: dict[str, Any] = {"field": _required(value.get("field"), f"{name}.field")}
    if value.get("change") is not None:
        if not isinstance(value["change"], bool):
            raise OntologyRequestError(f"{name}.change must be a boolean.")
        item["change"] = value["change"]
    if value.get("bins") is not None:
        if not isinstance(value["bins"], list):
            raise OntologyRequestError(f"{name}.bins must be a list.")
        item["bins"] = [_bin(raw, f"{name}.bins[{i}]") for i, raw in enumerate(value["bins"])]
    return item


def _bin(value: Any, name: str) -> dict[str, Any]:
    if not isinstance(value, dict) or set(value) - {"key", *_BOUNDS}:
        raise OntologyRequestError(f"{name} contains unsupported options.")
    result: dict[str, Any] = {"key": _required(value.get("key"), f"{name}.key")}
    for bound in _BOUNDS:
        if value.get(bound) is None:
            continue
        number = value[bound]
        if (
            isinstance(number, bool)
            or not isinstance(number, (int, float))
            or not math.isfinite(number)
        ):
            raise OntologyRequestError(f"{name}.{bound} must be a finite number.")
        result[bound] = number
    return result


def _required(value: Any, name: str) -> str:
    text = _text(value, name)
    if not text:
        raise OntologyRequestError(f"{name} is required.")
    return text


__all__ = ["normalize_transitions"]
