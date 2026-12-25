"""FRED observation row normalization."""

from __future__ import annotations

import math
from typing import Any, Optional


def _parse_value(raw: Any) -> Optional[float]:
    """FRED returns the literal string ``"."`` for missing observations."""

    if raw is None or raw == "" or raw == ".":
        return None
    try:
        as_float = float(raw)
    except (TypeError, ValueError):
        return None
    if math.isnan(as_float) or math.isinf(as_float):
        return None
    return as_float


def _row_from_observation(
    *,
    series_id: str,
    observation: dict[str, Any],
    metadata: dict[str, Any],
    synced_at: str,
) -> dict[str, Any]:
    return {
        "series_id": series_id,
        "date": observation.get("date"),
        "value": _parse_value(observation.get("value")),
        "realtime_start": observation.get("realtime_start"),
        "realtime_end": observation.get("realtime_end"),
        "series_title": metadata.get("title"),
        "units": metadata.get("units"),
        "frequency": metadata.get("frequency"),
        "seasonal_adjustment": metadata.get("seasonal_adjustment"),
        "synced_at": synced_at,
    }
