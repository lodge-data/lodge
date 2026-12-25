"""Authenticated, independently withdrawable restrictions on stored table rows."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import math
import uuid
from collections.abc import Mapping
from datetime import date, datetime, time
from decimal import Decimal
from typing import Any

from backend.core.tables.ingestion.column_schema import (
    INTERNAL_ACCESS_SOURCES_COLUMN,
    INTERNAL_ACCESS_TUPLE_COLUMN,
)

ROW_PROVENANCE_COLUMN = INTERNAL_ACCESS_SOURCES_COLUMN
OPERATIONS = frozenset({"read", "write", "export", "embed", "agent", "aggregate"})


class InvalidRowProvenance(PermissionError):
    """Stored or submitted row governance evidence does not match its content."""


def _value(value: Any) -> Any:
    """Typed, lossless JSON used only for content authentication, never display."""
    if value is None:
        return ["null"]
    if isinstance(value, bool):
        return ["bool", value]
    if isinstance(value, int):
        return ["int", str(value)]
    if isinstance(value, float):
        return ["float", value.hex() if math.isfinite(value) else str(value)]
    if isinstance(value, str):
        return ["text", value]
    if isinstance(value, bytes):
        return ["bytes", base64.b64encode(value).decode("ascii")]
    if isinstance(value, (datetime, date, time)):
        return [type(value).__name__, value.isoformat()]
    if isinstance(value, (Decimal, uuid.UUID)):
        return [type(value).__name__, str(value)]
    if isinstance(value, Mapping):
        return ["object", [[str(k), _value(v)] for k, v in sorted(value.items())]]
    if isinstance(value, (list, tuple)):
        return ["array", [_value(v) for v in value]]
    # Arrow scalars and NumPy scalars have stable Python equivalents.
    if hasattr(value, "as_py"):
        return _value(value.as_py())
    if hasattr(value, "item"):
        return _value(value.item())
    raise InvalidRowProvenance("A row value cannot be authenticated")


def canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def normalize_sources(raw: Any) -> dict[str, dict[str, str]]:
    if not isinstance(raw, dict) or set(raw) - OPERATIONS:
        raise InvalidRowProvenance("Invalid row restriction sources")
    result: dict[str, dict[str, str]] = {}
    for operation, contributions in raw.items():
        if not isinstance(contributions, dict):
            raise InvalidRowProvenance("Invalid row restriction contributions")
        normalized = {}
        for source, tuple_id in contributions.items():
            if source != "legacy" and not (
                isinstance(source, str) and source.startswith(("rule:", "lineage:", "direct:"))
            ):
                raise InvalidRowProvenance("Invalid row restriction owner")
            try:
                if source != "legacy":
                    uuid.UUID(source.split(":", 1)[1])
                normalized[source] = str(uuid.UUID(str(tuple_id)))
            except (ValueError, TypeError, AttributeError) as exc:
                raise InvalidRowProvenance("Invalid row restriction reference") from exc
        if normalized:
            result[operation] = normalized
    return result


def signing_payload(
    project_id: uuid.UUID,
    table_id: uuid.UUID,
    row: Mapping[str, Any],
    sources: dict[str, dict[str, str]],
) -> str:
    return canonical(
        {
            "version": 1,
            "project": str(project_id),
            "table": str(table_id),
            "data": hashlib.sha256(data_payload(row).encode()).hexdigest(),
            "sources": normalize_sources(sources),
        }
    )


def data_payload(row: Mapping[str, Any]) -> str:
    """Authenticate complete typed row data independently of its access envelope."""
    content = {
        key: value
        for key, value in row.items()
        if key not in {ROW_PROVENANCE_COLUMN, INTERNAL_ACCESS_TUPLE_COLUMN}
    }
    return canonical(_value(content))


def decode_provenance(value: Any) -> tuple[dict[str, dict[str, str]], str]:
    try:
        raw = json.loads(value) if isinstance(value, str) else value
        if not isinstance(raw, dict) or set(raw) != {"version", "sources", "mac"}:
            raise ValueError
        if raw["version"] != 1 or not isinstance(raw["mac"], str) or len(raw["mac"]) != 64:
            raise ValueError
        bytes.fromhex(raw["mac"])
        return normalize_sources(raw["sources"]), raw["mac"]
    except (ValueError, TypeError, KeyError) as exc:
        raise InvalidRowProvenance("Invalid row governance evidence") from exc


class RowProvenance:
    """A worker-local signer; its key is private and never stored in a data file."""

    def __init__(self, project_id: uuid.UUID, table_id: uuid.UUID, secret: bytes) -> None:
        if len(secret) != 32:
            raise ValueError("Row governance needs a 256-bit project key")
        self.project_id, self.table_id, self._secret = project_id, table_id, secret

    def sources(self, row: Mapping[str, Any]) -> dict[str, dict[str, str]]:
        raw = row.get(ROW_PROVENANCE_COLUMN)
        if raw is None:
            legacy = row.get(INTERNAL_ACCESS_TUPLE_COLUMN)
            return {} if legacy is None else {"read": {"legacy": str(uuid.UUID(str(legacy)))}}
        sources, mac = decode_provenance(raw)
        expected = self._mac(row, sources)
        if not hmac.compare_digest(mac, expected):
            raise InvalidRowProvenance("Row governance evidence does not match its source")
        return sources

    def _mac(self, row: Mapping[str, Any], sources: dict[str, dict[str, str]]) -> str:
        payload = signing_payload(self.project_id, self.table_id, row, sources)
        return hmac.new(self._secret, payload.encode(), hashlib.sha256).hexdigest()

    def stamp(self, row: Mapping[str, Any], sources: dict[str, dict[str, str]]) -> str:
        sources = normalize_sources(sources)
        return canonical({"version": 1, "sources": sources, "mac": self._mac(row, sources)})
