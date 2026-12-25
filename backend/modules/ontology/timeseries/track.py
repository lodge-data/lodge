"""Reading an entity's geographic history from its logical time-series fields.

A geographic series can be backed by either a DataTable reference (dense
telematics/AIS/GPS) or native governed observations (sparse attributed fields
such as a person's location over time). ``geo_track_binding`` names the logical
latitude and longitude properties; callers do not have to know which storage
backend holds them.

This is NOT read from a placement-history table, for two reasons that do not go away:
``entity_geo_positions`` is a derived sidecar rebuilt on every property write,
so a history fed from it would record when Lodge RECOMPUTED a placement rather
than when the truck moved -- re-materializing a 175k roster would emit 175k
identical "position changes" at one instant -- and it cannot represent motion
that predates Lodge, which is exactly the history a distributor arrives with.

WHAT A DRAWN LINE IS ALLOWED TO CLAIM
-------------------------------------
Two provenance classes, and they are not interchangeable:

``observed``
    The breadcrumbs themselves, in order. A feed pinging every 30 seconds
    already traces the road, because the road is where the asset was. A feed
    pinging every 15 minutes yields a straight segment across a lake, and that
    segment is an honest depiction of ignorance. Nothing here smooths, splines
    or densifies it. A curve fitted through sparse pings would look like a
    surveyed route and would be invented, which is the mistake that got the
    generated square facility footprint deleted.

``supplied``
    Real path geometry that ARRIVED WITH THE SOURCE, one LINESTRING per
    observation, named by ``geo_track_binding.path_property``. Most TMS and
    telematics exports carry it. Drawing it is honest because the geometry is
    the source's.

Both are returned. They are never merged into one polyline: a segment carries
its pings AND, separately, whatever supplied geometry those pings came with, so
the renderer can draw and label the two distinctly rather than presenting a
line that is partly measured and partly given.

Native observations with ``valid_from`` are not motion and draw no line. They
are effective geographic states: the point appears only while its declared
valid interval contains the playhead. The response retains both observation
ids, evidence strings, and source locator so the state remains attributable.

THE SEAM FOR MAP MATCHING (not implemented, deliberately)
---------------------------------------------------------
Snapping sparse pings to a road network is a real feature and a genuinely
DERIVED one: it needs a routing engine (self-hosted Valhalla or OSRM, the way
this repo self-hosts its tile sources), and everything it emits is inferred.
Adding it touches exactly four places and reshapes nothing:

1. ``GEO_TRACK_PROVENANCES`` in ``models/knowledge/entity_type_definitions``
   gains ``inferred``.
2. A producer builds :class:`TrackPath` values with that provenance from a
   segment's ``points``. :class:`TrackPath` already carries provenance per path
   rather than per segment, so an inferred path sits beside a supplied one with
   no new field.
3. ``TrackSegment.paths`` carries them back; nothing in the response shape
   changes.
4. The frontend legend names the third class, the way ``GeoEvidenceLegend``
   names source-backed versus model-inferred links.

What must NOT happen is an inferred path being emitted as ``observed`` or
``supplied``, or this module acquiring a routing dependency.

CORRECTNESS RULES THIS MODULE EXISTS TO HOLD
--------------------------------------------
- Latitude and longitude are read FROM THE SAME ROW in ONE query, never read
  separately and zipped on timestamp. Two independent reads at
  ``granularity=hour`` can bucket differently when one column has a null, and
  the failure is a coordinate assembled from two different observations -- a
  vessel placed in a field in Kansas. When coarsening, ``arg_max`` is keyed on
  the identical timestamp expression for every column, and it is never ``AVG``:
  averaging two positions produces a point the asset never occupied.
- Native latitude and longitude observations pair only when their effective
  time, validity end, observed time, actor, and source locator agree. Matching
  timestamps alone are not lineage and are never enough to manufacture a pair.
- One segment PER SOURCE GROUP, never interleaved. A merged entity that is two
  source records is two vessels' breadcrumbs; interleaving them on the time axis
  draws a saw-tooth teleporting between the two, which is what
  ``service._read_merged_series`` does and is right for a scalar and
  catastrophic for a path.
- Out-of-range points are dropped PER POINT and counted. A GPS unit emitting
  ``0,0`` on signal loss must not draw a line to the Gulf of Guinea.
- Over budget returns ZERO points, not a prefix. A path cut at a point budget is
  not a short answer, it is a claim the asset stopped moving there.
"""

from __future__ import annotations

import math
import uuid
from datetime import datetime, timedelta
from typing import Any

from sqlmodel import Session

from backend.models.tables.data_tables import DataTable
from backend.modules.ontology.geo.track_bindings import GeoTrackBinding
from backend.modules.ontology.timeseries.native_geo_series import read_native_geo_series
from backend.modules.ontology.timeseries.query import (
    query_timeseries_datatable as query_datatable,
)
from backend.modules.ontology.timeseries.service import (
    GRANULARITY_BUCKETS,
    MAX_QUERY_SPAN,
    Granularity,
)
from backend.modules.ontology.timeseries.sql import (
    TimeSeriesReadError,
    duckdb_utc_timestamp,
    safe_identifier,
)
from backend.modules.ontology.timeseries.track_models import (
    EntityTrack,
    TrackPath,
    TrackPoint,
    TrackSegment,
    TrackStatus,
    TrackValidityPoint,
)
from backend.modules.ontology.timeseries.track_support import (
    SourceGroup as _SourceGroup,
)
from backend.modules.ontology.timeseries.track_support import (
    build_source_groups,
)
from backend.modules.ontology.timeseries.track_support import (
    group_sql_parts as _group_sql_parts,
)
from backend.modules.ontology.timeseries.track_support import (
    supplied_path as _supplied_path,
)
from backend.modules.ontology.timeseries.track_support import (
    utc_track_timestamp as _utc_track_timestamp,
)

# Points one entity's track may carry before the answer becomes a refusal. Sized
# so a fleet request stays a bounded payload; the refusal names the real count,
# so an operator is never shown a truncated path they cannot distinguish from a
# stationary asset.
GEO_TRACK_POINT_BUDGET = 10_000

# Vertices one supplied LINESTRING may contribute. A source that ships a
# million-vertex leg is a data error, and it is refused per path rather than
# silently simplified: simplifying supplied geometry would make it partly ours.
GEO_TRACK_SUPPLIED_PATH_VERTEX_CAP = 10_000

# Nominal seconds per bucket, coarsest last. Used only to BOUND how many points
# a coarser granularity could possibly produce (a bucketed read yields at most
# one point per bucket per source group), which is what makes
# ``suggested_granularity`` a guarantee rather than a guess. Month and year are
# nominal on purpose; an upper bound that is slightly generous still bounds.
_GRANULARITY_LADDER: tuple[tuple[Granularity, float], ...] = (
    ("minute", 60.0),
    ("hour", 3_600.0),
    ("day", 86_400.0),
    ("month", 28 * 86_400.0),
    ("year", 365 * 86_400.0),
)


def granularity_for_span(requested: Granularity, span: timedelta) -> Granularity:
    """The finest granularity at or coarser than ``requested`` whose scan cap holds ``span``.

    ``MAX_QUERY_SPAN`` bounds DataTable scan work, not what may be asked; a
    window adopted from decades of valid time is coarsened to fit rather than
    refused. Native valid-time observations are never bucketed, so they lose
    nothing, and the response names the granularity actually used.
    """

    order = tuple(MAX_QUERY_SPAN)
    for candidate in order[order.index(requested) :]:
        if span <= MAX_QUERY_SPAN[candidate]:
            return candidate
    raise TimeSeriesReadError(
        "bad_request",
        f"requested span exceeds the {MAX_QUERY_SPAN[order[-1]].days}-day cap at every "
        "granularity; narrow the range.",
    )


def read_entity_track(
    session: Session,
    *,
    entity_id: uuid.UUID,
    entity_type: str,
    binding: GeoTrackBinding | None,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    start: datetime,
    end: datetime,
    granularity: Granularity,
    point_budget: int = GEO_TRACK_POINT_BUDGET,
) -> EntityTrack:
    """Read one entity's track. Never raises for "this entity does not move"."""

    if start > end:
        raise TimeSeriesReadError("bad_request", "start must be <= end.")
    max_span = MAX_QUERY_SPAN[granularity]
    if (end - start) > max_span:
        raise TimeSeriesReadError(
            "bad_request",
            f"requested span exceeds the {max_span.days}-day cap for "
            f"granularity {granularity!r}; narrow the range or coarsen the granularity.",
        )

    def _empty(status: TrackStatus) -> EntityTrack:
        return EntityTrack(
            entity_id=entity_id,
            entity_type=entity_type,
            status=status,
            granularity=granularity,
            start=start,
            end=end,
            point_count=0,
            point_budget=point_budget,
            suggested_granularity=None,
            segments=[],
        )

    if binding is None:
        return _empty("no_binding")

    groups = _source_groups(
        session,
        entity_id=entity_id,
        binding=binding,
        tenant_id=tenant_id,
        project_id=project_id,
    )
    native = read_native_geo_series(
        session,
        entity_id=entity_id,
        project_id=project_id,
        tenant_id=tenant_id,
        lat_property=binding.lat_property,
        lon_property=binding.lon_property,
        start=start,
        end=end,
        point_budget=point_budget,
    )
    if not groups and native.segment is None and native.point_count == 0:
        return _empty("no_observations")

    # Each source query carries its exact count as a window value alongside a
    # bounded prefix. This avoids the old count-then-read double scan while
    # retaining an exact over-budget refusal.
    total = native.point_count
    source_segments: list[TrackSegment] = []
    for group in groups:
        remaining = max(point_budget - total, 0)
        segment, group_count = _read_group(
            session,
            group=group,
            start=start,
            end=end,
            granularity=granularity,
            result_limit=remaining + 1,
        )
        total += group_count
        source_segments.append(segment)
    if total > point_budget:
        return EntityTrack(
            entity_id=entity_id,
            entity_type=entity_type,
            status="over_budget",
            granularity=granularity,
            start=start,
            end=end,
            point_count=total,
            point_budget=point_budget,
            suggested_granularity=_suggested_granularity(
                granularity=granularity,
                span=end - start,
                group_count=len(groups),
                fixed_points=native.point_count,
                point_budget=point_budget,
            ),
            segments=[],
        )

    segments = source_segments
    if native.segment is not None:
        segments.append(native.segment)
    segments = [
        segment
        for segment in segments
        if segment.points
        or segment.validity_points
        or segment.paths
        or segment.unpaired_points
        or segment.out_of_range_points
    ]
    return EntityTrack(
        entity_id=entity_id,
        entity_type=entity_type,
        status="ok",
        granularity=granularity,
        start=start,
        end=end,
        point_count=sum(len(segment.points) + len(segment.validity_points) for segment in segments),
        point_budget=point_budget,
        suggested_granularity=None,
        segments=segments,
    )


def _source_groups(
    session: Session,
    *,
    entity_id: uuid.UUID,
    binding: GeoTrackBinding,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
) -> list[_SourceGroup]:
    return build_source_groups(
        session,
        entity_id=entity_id,
        binding=binding,
        tenant_id=tenant_id,
        project_id=project_id,
    )


def _read_group(
    session: Session,
    *,
    group: _SourceGroup,
    start: datetime,
    end: datetime,
    granularity: Granularity,
    result_limit: int = GEO_TRACK_POINT_BUDGET + 1,
) -> tuple[TrackSegment, int]:
    """One query, one source, lat and lon and path from the SAME row."""

    datatable, ts_expr, where_sql, identity_params = _group_sql_parts(session, group=group)
    lat_col = safe_identifier(group.lat_column, kind="latitude column")
    lon_col = safe_identifier(group.lon_column, kind="longitude column")
    path_col = (
        safe_identifier(group.path_column, kind="path column")
        if group.path_column is not None
        else None
    )

    if granularity == "raw":
        selected = [f"{ts_expr} AS ts", f"dt.{lat_col} AS lat", f"dt.{lon_col} AS lon"]
        if path_col is not None:
            selected.append(f"dt.{path_col} AS path")
        source_sql = (
            f"SELECT {', '.join(selected)}, COUNT(*) OVER () AS total_n "
            f"FROM dt WHERE {where_sql} ORDER BY ts ASC, lat, lon LIMIT {result_limit}"
        )
    else:
        bucket = GRANULARITY_BUCKETS[granularity]
        # arg_max on the IDENTICAL ts expression for every column. That is what
        # makes the coarsened triple one real observation rather than three
        # columns picked independently. AVG is never an option here: the mean of
        # two positions is a place the asset was not.
        selected = [
            f"time_bucket({bucket}, {ts_expr}) AS ts",
            f"arg_max(dt.{lat_col}, {ts_expr}) AS lat",
            f"arg_max(dt.{lon_col}, {ts_expr}) AS lon",
        ]
        if path_col is not None:
            selected.append(f"arg_max(dt.{path_col}, {ts_expr}) AS path")
        inner = ", ".join(selected)
        outer_columns = "ts, lat, lon" + (", path" if path_col is not None else "")
        source_sql = (
            f"SELECT {outer_columns}, COUNT(*) OVER () AS total_n FROM ("
            f"SELECT {inner} FROM dt WHERE {where_sql} GROUP BY ts"
            f") AS bucketed ORDER BY ts ASC LIMIT {result_limit}"
        )

    rows = _run(
        session,
        datatable,
        source_sql,
        params=[duckdb_utc_timestamp(start), duckdb_utc_timestamp(end), *identity_params],
        source_columns=list(
            dict.fromkeys(
                [
                    safe_identifier(group.timestamp_column, kind="timestamp column"),
                    lat_col,
                    lon_col,
                    *([path_col] if path_col is not None else []),
                    *(
                        safe_identifier(column, kind="identity column")
                        for column in (group.identity_filter or {})
                    ),
                ]
            )
        ),
    )

    points: list[TrackPoint] = []
    paths: list[TrackPath] = []
    out_of_range = 0
    total_count = int(rows[0].get("total_n") or 0) if rows else 0
    for row in rows:
        timestamp = row.get("ts")
        if not isinstance(timestamp, datetime):
            continue
        # DuckDB returns a timezone-naive datetime for the normalized UTC
        # TIMESTAMP stored by DataTables. Leaving it naive makes JSON clients
        # interpret it as their local wall clock, shifting every live fix by
        # the browser's UTC offset and hiding the asset before its apparent
        # first observation. Restore the instant contract at the reader edge.
        timestamp = _utc_track_timestamp(timestamp)
        position = _coerce_position(row.get("lat"), row.get("lon"))
        if position is None:
            # Counted, not silently swallowed. A unit reporting 0,0 on signal
            # loss is in range and is a different bug; this is the null,
            # non-numeric and beyond-the-poles case.
            out_of_range += 1
            continue
        lat, lon = position
        points.append(TrackPoint(timestamp=timestamp, lon=lon, lat=lat))
        if path_col is not None:
            supplied = _supplied_path(row.get("path"), timestamp=timestamp)
            if supplied is not None:
                paths.append(supplied)

    return (
        TrackSegment(
            source_kind="datatable",
            source_id=str(group.datatable_id),
            datatable_id=group.datatable_id,
            identity_filter_key=group.identity_filter_key,
            points=points,
            validity_points=[],
            paths=paths,
            out_of_range_points=out_of_range,
        ),
        total_count,
    )


def _run(
    session: Session,
    datatable: DataTable,
    sql: str,
    *,
    params: list[Any],
    source_columns: list[str],
) -> list[dict[str, Any]]:
    result = query_datatable(
        session,
        datatable,
        sql,
        params=params,
        source_columns=source_columns,
    )
    return [dict(row) for row in result.rows]


def _coerce_position(lat_value: Any, lon_value: Any) -> tuple[float, float] | None:
    """A finite, on-Earth (lat, lon), or ``None``; invalid fixes are counted."""

    try:
        lat = float(lat_value)
        lon = float(lon_value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(lat) or not math.isfinite(lon):
        return None
    if lat < -90.0 or lat > 90.0:
        return None
    if lon < -180.0 or lon > 180.0:
        return None
    return lat, lon


def _suggested_granularity(
    *,
    granularity: Granularity,
    span: timedelta,
    group_count: int,
    fixed_points: int = 0,
    point_budget: int,
) -> Granularity | None:
    """The finest coarser granularity guaranteed to fit the budget, or ``None``."""

    span_seconds = max(span.total_seconds(), 0.0)
    groups = max(group_count, 0)
    fixed = max(fixed_points, 0)
    if fixed > point_budget:
        return None
    started = granularity == "raw"
    for candidate, bucket_seconds in _GRANULARITY_LADDER:
        if not started:
            if candidate == granularity:
                started = True
            continue
        upper_bound = fixed + math.ceil(span_seconds / bucket_seconds) * groups
        if upper_bound <= point_budget:
            return candidate
    return None


__all__ = [
    "GEO_TRACK_POINT_BUDGET",
    "GEO_TRACK_SUPPLIED_PATH_VERTEX_CAP",
    "EntityTrack",
    "TrackPath",
    "TrackPoint",
    "TrackSegment",
    "TrackStatus",
    "TrackValidityPoint",
    "granularity_for_span",
    "read_entity_track",
]
