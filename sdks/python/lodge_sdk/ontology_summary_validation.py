"""Validation shared by Python SDK time-series summary reads."""

from __future__ import annotations

from typing import Any

from lodge_sdk.ontology_summary_transitions import normalize_transitions
from lodge_sdk.ontology_validation import OntologyRequestError, _iso, _strings, _text

_SUMMARY_VALUE_FIELDS = {
    "count",
    "numeric_count",
    "sum",
    "mean",
    "min",
    "max",
    "first",
    "last",
    "source_ref_ids",
}
_SUMMARY_PROJECTION_MEASURES = {
    "entity_count",
    "window_entity_count",
    "group_count",
    "observation_count",
    "group_change_count",
}
_SUMMARY_OPTIONS = {
    "start",
    "end",
    "anchor_property",
    "group_by",
    "timestamp_mode",
    "include_source_refs",
    "wire_format",
    "value_fields",
    "windows",
    "projection",
}


def normalize_history_summary(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict) or set(value) - _SUMMARY_OPTIONS:
        raise OntologyRequestError("history_summary contains unsupported options.")
    anchor = _text(value.get("anchor_property"), "anchor_property")
    if not anchor:
        raise OntologyRequestError("anchor_property is required.")
    timestamp_mode = value.get("timestamp_mode", "all")
    if timestamp_mode not in {"all", "bounds", "none"}:
        raise OntologyRequestError("timestamp_mode must be all, bounds, or none.")
    include_refs = value.get("include_source_refs", True)
    if not isinstance(include_refs, bool):
        raise OntologyRequestError("include_source_refs must be a boolean.")
    wire_format = value.get("wire_format")
    if wire_format is not None and wire_format not in {"objects", "compact"}:
        raise OntologyRequestError("wire_format must be objects or compact.")
    value_fields = (
        _strings(value.get("value_fields"), "value_fields") if "value_fields" in value else None
    )
    if value_fields is not None and (
        not value_fields or any(field not in _SUMMARY_VALUE_FIELDS for field in value_fields)
    ):
        raise OntologyRequestError("value_fields contains an unsupported summary field.")
    return {
        "start": _iso(value.get("start"), "start"),
        "end": _iso(value.get("end"), "end"),
        "anchor_property": anchor,
        "group_by": _strings(value.get("group_by"), "group_by"),
        **({"timestamp_mode": timestamp_mode} if "timestamp_mode" in value else {}),
        **({"include_source_refs": include_refs} if "include_source_refs" in value else {}),
        # "compact" names the densest wire the SDK decodes; the response is
        # restored to the ordinary summary objects before it is returned.
        **(
            {"wire_format": "columnar" if wire_format == "compact" else wire_format}
            if wire_format
            else {}
        ),
        **({"value_fields": value_fields} if value_fields is not None else {}),
        **({"windows": _summary_windows(value["windows"])} if "windows" in value else {}),
        **(
            {"projection": _summary_projection(value["projection"])}
            if "projection" in value
            else {}
        ),
    }


def _summary_projection(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict) or not value or set(value) - {"measures", "transitions"}:
        raise OntologyRequestError("projection must contain measures or transitions.")
    measures = _strings(value.get("measures"), "projection.measures")
    if not measures and "transitions" not in value:
        raise OntologyRequestError("projection must contain measures or transitions.")
    if any(measure not in _SUMMARY_PROJECTION_MEASURES for measure in measures):
        raise OntologyRequestError("projection.measures contains an unsupported measure.")
    if len(set(measures)) != len(measures):
        raise OntologyRequestError("projection.measures must be unique.")
    return {
        "measures": measures,
        **(
            {"transitions": normalize_transitions(value["transitions"])}
            if "transitions" in value
            else {}
        ),
    }


def _summary_windows(value: Any) -> list[dict[str, str]]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise OntologyRequestError("windows must be a list.")
    windows = []
    for index, raw in enumerate(value):
        if not isinstance(raw, dict) or set(raw) != {"key", "start", "end"}:
            raise OntologyRequestError(f"windows[{index}] must contain key, start, and end.")
        key = _text(raw.get("key"), f"windows[{index}].key")
        if not key:
            raise OntologyRequestError(f"windows[{index}].key is required.")
        windows.append(
            {
                "key": key,
                "start": _iso(raw.get("start"), f"windows[{index}].start"),
                "end": _iso(raw.get("end"), f"windows[{index}].end"),
            }
        )
    return windows


__all__ = ["normalize_history_summary"]
