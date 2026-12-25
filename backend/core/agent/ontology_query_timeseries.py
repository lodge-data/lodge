"""Bounded time-series reads and instant parsing for the ontology query tool."""

from datetime import datetime
from typing import Any

from backend.core.utils.datetime import parse_iso_instant

# Series reads are bounded twice: at most this many entities per call, and
# at most this many points per entity, because tool results persist in
# conversation history and are re-sent every turn.
MAX_TIMESERIES_ENTITIES = 5
MAX_TIMESERIES_POINTS = 200


def read_timeseries_for_agent(
    session: Any,
    *,
    entity: Any,
    property_name: str,
    tenant_id: Any,
    tool_input: dict,
) -> dict:
    """Read a bounded series for one entity, agent-shaped (never raises)."""
    from datetime import datetime, timedelta, timezone
    from typing import cast, get_args

    from backend.modules.ontology.timeseries.service import (
        MAX_QUERY_SPAN,
        Granularity,
        TimeSeriesReadError,
        read_entity_timeseries,
    )

    raw_granularity = str(tool_input.get("timeseries_granularity") or "raw")
    if raw_granularity not in get_args(Granularity):
        return {
            "error": f"unknown timeseries_granularity {raw_granularity!r}",
            "hint": "one of raw, minute, hour, day, month, year",
        }
    granularity = cast(Granularity, raw_granularity)
    try:
        end = parse_as_of(tool_input.get("timeseries_end"))
        start = parse_as_of(tool_input.get("timeseries_start"))
    except ValueError as exc:
        return {"error": str(exc), "hint": "timeseries_start/end accept ISO dates or a year"}
    if end is None:
        # Slightly future-ended so an in-progress season's rows land inside.
        end = datetime.now(timezone.utc) + timedelta(days=366)
    if start is None:
        # Default to the full permitted span for the granularity so
        # coarse-grained (season-style) series return their whole history
        # without the agent guessing bounds.
        start = end - MAX_QUERY_SPAN[granularity]
    try:
        read = read_entity_timeseries(
            session,
            entity=entity,
            property_name=property_name,
            tenant_id=tenant_id,
            start=start,
            end=end,
            granularity=granularity,
            limit=MAX_TIMESERIES_POINTS,
        )
    except TimeSeriesReadError as exc:
        return {"error": exc.detail, "kind": exc.kind}
    return {
        "property": read.property_name,
        "value_type": read.value_type,
        "granularity": read.granularity,
        "start": read.start.isoformat(),
        "end": read.end.isoformat(),
        "point_count": read.point_count,
        "truncated": read.truncated,
        "points": [
            {
                "timestamp": point["timestamp"].isoformat(),
                "value": point["value"],
                **(
                    {
                        "observed_at": point["observed_at"].isoformat(),
                        "valid_from": (
                            point["valid_from"].isoformat()
                            if point.get("valid_from") is not None
                            else None
                        ),
                        "valid_to": (
                            point["valid_to"].isoformat()
                            if point.get("valid_to") is not None
                            else None
                        ),
                    }
                    if point.get("observed_at") is not None
                    else {}
                ),
            }
            for point in read.points
        ],
    }


def parse_as_of(raw: Any) -> datetime | None:
    """Parse the optional as_of input (ISO date/datetime or 4-digit year).

    Invalid input raises ValueError so the agent sees a correctable error
    instead of silently querying the timeless graph.
    """
    if raw in (None, ""):
        return None
    text = str(raw).strip()
    if text.isdigit() and len(text) == 4:
        # Deferred import: backend.core must not import backend.modules at
        # module import time. year_probe_instant owns the guarantee that
        # this instant falls inside the write side's year expansion.
        from backend.modules.ontology.tabular_mapping.valid_time import (
            year_probe_instant,
        )

        return year_probe_instant(int(text))
    try:
        return parse_iso_instant(text)
    except ValueError:
        raise ValueError(
            f"as_of {text!r} is not an ISO date, ISO datetime, or 4-digit year."
        ) from None


__all__ = [
    "MAX_TIMESERIES_ENTITIES",
    "parse_as_of",
    "read_timeseries_for_agent",
]
