"""Record ID and JSON flattening helpers for college sports data connectors."""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

_CAMEL_BOUNDARY_RE = re.compile(r"([a-z0-9])([A-Z])")
_UNSAFE_COLUMN_RE = re.compile(r"[^a-z0-9_]+")


def _normalize_column_name(name: str) -> str:
    expanded = _CAMEL_BOUNDARY_RE.sub(r"\1_\2", str(name)).lower()
    safe = _UNSAFE_COLUMN_RE.sub("_", expanded).strip("_")
    if not safe:
        return "field"
    if safe[0].isdigit():
        safe = f"col_{safe}"
    return safe[:63]


def _json_cell(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)


def _dedupe_column(base: str, row: dict[str, Any]) -> str:
    if base not in row:
        return base
    i = 2
    while f"{base}_{i}" in row:
        i += 1
    return f"{base}_{i}"


def _flatten_value(prefix: str, value: Any, row: dict[str, Any]) -> None:
    if isinstance(value, dict):
        if not value:
            row[_dedupe_column(prefix, row)] = None
            return
        for key, nested in value.items():
            nested_name = _normalize_column_name(f"{prefix}_{key}")
            _flatten_value(nested_name, nested, row)
        return
    column = _dedupe_column(prefix, row)
    if isinstance(value, (list, tuple)):
        row[column] = _json_cell(value)
    else:
        row[column] = value


def _flatten_record(record: Any) -> dict[str, Any]:
    if not isinstance(record, dict):
        return {"value": _json_cell(record) if isinstance(record, (list, tuple)) else record}
    row: dict[str, Any] = {}
    for key, value in record.items():
        _flatten_value(_normalize_column_name(key), value, row)
    return row


def _record_id(stream_name: str, record: Any) -> str:
    payload = _json_cell(record)
    return hashlib.sha256(f"{stream_name}:{payload}".encode("utf-8")).hexdigest()[:32]


def _records_from_payload(payload: Any) -> list[Any]:
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for key in ("data", "results", "items"):
            value = payload.get(key)
            if isinstance(value, list):
                return value
        return [payload]
    return [{"value": payload}]
