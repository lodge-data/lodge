"""Shared temporal bounds for operational-map reads."""

from __future__ import annotations

from datetime import datetime, timedelta

from fastapi import HTTPException

# A well-formedness bound, mirroring ``GEO_TEMPORAL_MAX_WINDOW_SECONDS`` in
# ``frontend/.../geo/geoTemporal.ts``: governed history spans decades, and the
# map adopts its window from the data. Work is bounded per route (entity and
# event caps, the per-granularity scan span in ``timeseries.service``), not here.
GEO_REPLAY_MAX_WINDOW = timedelta(days=100 * 366)


def require_geo_replay_window(start: datetime, end: datetime) -> None:
    """Reject ambiguous or unbounded replay questions before any data scan."""

    if start.tzinfo is None or start.utcoffset() is None:
        raise HTTPException(status_code=422, detail="start must include a timezone")
    if end.tzinfo is None or end.utcoffset() is None:
        raise HTTPException(status_code=422, detail="end must include a timezone")
    duration = end - start
    if duration <= timedelta(0) or duration > GEO_REPLAY_MAX_WINDOW:
        raise HTTPException(
            status_code=422,
            detail="replay window must be greater than zero and at most 100 years",
        )


__all__ = ["GEO_REPLAY_MAX_WINDOW", "require_geo_replay_window"]
