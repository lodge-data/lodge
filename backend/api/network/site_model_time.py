"""Shared world-clock parsing for site-model reads."""

from __future__ import annotations

import math
from datetime import datetime, timezone

from fastapi import HTTPException


def site_model_world_time(epoch_seconds: float | None) -> datetime:
    timestamp = (
        epoch_seconds if epoch_seconds is not None else datetime.now(timezone.utc).timestamp()
    )
    if not math.isfinite(timestamp):
        raise HTTPException(status_code=422, detail="World time must be finite")
    try:
        return datetime.fromtimestamp(timestamp, tz=timezone.utc)
    except (OverflowError, OSError, ValueError) as exc:
        raise HTTPException(
            status_code=422, detail="World time is outside the supported range"
        ) from exc


__all__ = ["site_model_world_time"]
