"""Shared primitives for datatable column-statistics services."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal

# "transaction" is the DuckDB-on-Parquet tier.
# "archive" is the cold-storage fallback.
ColumnDataSource = Literal["transaction", "archive"]


def normalize_scalar(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: normalize_scalar(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [normalize_scalar(item) for item in value]
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, uuid.UUID):
        return str(value)
    if hasattr(value, "item"):
        return normalize_scalar(value.item())
    return value


def stable_distinct_key(value: Any) -> tuple[str, str]:
    normalized = normalize_scalar(value)
    return (type(normalized).__name__, repr(normalized))
