"""Read paired geographic coordinates from native entity observations.

Native observations are the sparse, governed counterpart to DataTable-backed
telemetry.  Pairing happens on the observation's valid-time identity and never
by independently sorting latitude and longitude and zipping them.  Ambiguous
or half coordinates are counted and omitted instead of manufacturing a place.
"""

from __future__ import annotations

import json
import math
import uuid
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import and_, func, or_
from sqlmodel import Session, col, select

from backend.models.knowledge.entity_timeseries_observations import (
    EntityTimeSeriesObservation,
)
from backend.modules.ontology.timeseries.track_models import (
    TrackPoint,
    TrackSegment,
    TrackValidityPoint,
)


@dataclass(frozen=True)
class NativeGeoSeries:
    segment: TrackSegment | None
    point_count: int


def native_row_cap(point_budget: int) -> int:
    """Rows a native read may fetch before it is over budget without being read.

    Two rows per point (one per axis), so a series that fits the budget always
    fits the cap. The window is allowed to span a century; the fetch is not
    allowed to grow with it.
    """

    return 2 * point_budget + 2


def read_native_geo_series(
    session: Session,
    *,
    entity_id: uuid.UUID,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    lat_property: str,
    lon_property: str,
    start: datetime,
    end: datetime,
    point_budget: int,
) -> NativeGeoSeries:
    """Return unambiguously paired native coordinates intersecting a window.

    Reads at most ``native_row_cap(point_budget)`` rows. Past that the series
    is reported as over budget with no segment, the same refusal the DataTable
    path makes, rather than materialising an unbounded history in memory.
    """

    statement = _observations_statement(
        entity_ids=(entity_id,),
        project_id=project_id,
        tenant_id=tenant_id,
        lat_property=lat_property,
        lon_property=lon_property,
    ).where(
        or_(
            and_(
                col(EntityTimeSeriesObservation.valid_from).is_not(None),
                col(EntityTimeSeriesObservation.valid_from) <= end,
                or_(
                    col(EntityTimeSeriesObservation.valid_to).is_(None),
                    col(EntityTimeSeriesObservation.valid_to) >= start,
                ),
            ),
            and_(
                col(EntityTimeSeriesObservation.valid_from).is_(None),
                col(EntityTimeSeriesObservation.observed_at) >= start,
                col(EntityTimeSeriesObservation.observed_at) <= end,
            ),
        )
    )
    row_cap = native_row_cap(point_budget)
    rows = list(session.scalars(statement.limit(row_cap + 1)).all())
    if len(rows) > row_cap:
        return NativeGeoSeries(segment=None, point_count=point_budget + 1)

    paired, unpaired = _paired_by_lineage(
        (row for row in rows if _intersects(row, start=start, end=end)),
        lat_property=lat_property,
        lon_property=lon_property,
    )

    points: list[TrackPoint] = []
    validity_points: list[TrackValidityPoint] = []
    out_of_range = 0
    for latitude, longitude in paired:
        position = _coerce_position(latitude.value, longitude.value)
        if position is None:
            out_of_range += 1
            continue
        lat, lon = position
        effective = latitude.valid_from or latitude.observed_at
        if latitude.valid_from is None:
            points.append(TrackPoint(timestamp=effective, lon=lon, lat=lat))
            continue
        validity_points.append(
            TrackValidityPoint(
                valid_from=effective,
                valid_to=latitude.valid_to,
                observed_at=max(latitude.observed_at, longitude.observed_at),
                lon=lon,
                lat=lat,
                latitude_observation_id=latitude.id,
                longitude_observation_id=longitude.id,
                latitude_evidence=latitude.evidence,
                longitude_evidence=longitude.evidence,
                source_locator=_combined_locator(latitude, longitude),
            )
        )

    points.sort(key=lambda point: point.timestamp)
    validity_points.sort(key=lambda point: (point.valid_from, point.observed_at))
    point_count = len(points) + len(validity_points)
    if point_count == 0 and unpaired == 0 and out_of_range == 0:
        return NativeGeoSeries(segment=None, point_count=0)
    return NativeGeoSeries(
        segment=TrackSegment(
            source_kind="native",
            source_id="native-observations",
            datatable_id=None,
            identity_filter_key="native-observations",
            points=points,
            validity_points=validity_points,
            paths=[],
            out_of_range_points=out_of_range,
            unpaired_points=unpaired,
        ),
        point_count=point_count,
    )


def latest_native_positions(
    session: Session,
    *,
    entity_ids: Sequence[uuid.UUID],
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    lat_property: str,
    lon_property: str,
    as_of: datetime,
) -> dict[uuid.UUID, tuple[float, float]]:
    """Each entity's latest known native coordinate at or before ``as_of``.

    "Latest known" is the most recent effective time (``valid_from``, else
    ``observed_at``) not after ``as_of``; whether that stay has since ended
    does not matter, because the question is where the entity was last
    placed. Two statements for the whole batch, and the second reads only the
    rows AT each entity's latest instant, so a long history costs the index
    walk and nothing more. An entity whose latest instant does not pair
    cleanly (two sources disagreeing at once) gets no position rather than an
    older one presented as current.
    """

    if not entity_ids:
        return {}
    rows = latest_observation_rows(
        session,
        entity_ids=entity_ids,
        project_id=project_id,
        tenant_id=tenant_id,
        property_names=(lat_property, lon_property),
        as_of=as_of,
        per_property=False,
    )

    by_entity: dict[uuid.UUID, list[EntityTimeSeriesObservation]] = defaultdict(list)
    for row in rows:
        by_entity[row.entity_id].append(row)
    latest: dict[uuid.UUID, tuple[float, float]] = {}
    for entity_id, entity_rows in by_entity.items():
        paired, _ = _paired_by_lineage(
            entity_rows, lat_property=lat_property, lon_property=lon_property
        )
        for latitude, longitude in paired:
            position = _coerce_position(latitude.value, longitude.value)
            if position is not None:
                latest[entity_id] = position
                break
    return latest


def _observations_statement(
    *,
    entity_ids: Sequence[uuid.UUID],
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    lat_property: str,
    lon_property: str,
) -> Any:
    """The two coordinate axes of ``entity_ids``, scoped to project and tenant."""

    return observations_statement(
        entity_ids=entity_ids,
        project_id=project_id,
        tenant_id=tenant_id,
        property_names=(lat_property, lon_property),
    )


def observations_statement(
    *,
    entity_ids: Sequence[uuid.UUID],
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    property_names: Sequence[str],
) -> Any:
    """Native observations of ``property_names`` on ``entity_ids``, scoped to project and tenant."""

    statement = (
        select(EntityTimeSeriesObservation)
        .where(col(EntityTimeSeriesObservation.entity_id).in_(tuple(entity_ids)))
        .where(EntityTimeSeriesObservation.project_id == project_id)
        .where(col(EntityTimeSeriesObservation.property_name).in_(tuple(property_names)))
    )
    if tenant_id is None:
        return statement.where(col(EntityTimeSeriesObservation.tenant_id).is_(None))
    return statement.where(EntityTimeSeriesObservation.tenant_id == tenant_id)


def latest_observation_rows(
    session: Session,
    *,
    entity_ids: Sequence[uuid.UUID],
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    property_names: Sequence[str],
    as_of: datetime,
    per_property: bool,
) -> list[EntityTimeSeriesObservation]:
    """The rows AT each entity's latest effective instant not after ``as_of``.

    Effective time is ``valid_from``, else ``observed_at``. Two statements for
    the whole batch, and the second reads only the rows at the latest instant
    -- per (entity, property) when ``per_property``, else per entity across
    all the named properties (how a coordinate pair is paired) -- so a long
    history costs the index walk and nothing more. Newest ``observed_at``
    first, so a caller taking the first row per key takes the most recently
    reported one.
    """

    if not entity_ids or not property_names:
        return []
    effective = func.coalesce(
        EntityTimeSeriesObservation.valid_from, EntityTimeSeriesObservation.observed_at
    )
    scoped = observations_statement(
        entity_ids=entity_ids,
        project_id=project_id,
        tenant_id=tenant_id,
        property_names=property_names,
    ).where(effective <= as_of)
    keys: list[Any] = [col(EntityTimeSeriesObservation.entity_id)]
    if per_property:
        keys.append(col(EntityTimeSeriesObservation.property_name))
    latest_at = (
        scoped.with_only_columns(*keys, func.max(effective).label("at")).group_by(*keys).subquery()
    )
    join_on = [col(EntityTimeSeriesObservation.entity_id) == latest_at.c.entity_id]
    if per_property:
        join_on.append(col(EntityTimeSeriesObservation.property_name) == latest_at.c.property_name)
    return list(
        session.scalars(
            scoped.join(latest_at, and_(*join_on, effective == latest_at.c.at)).order_by(
                col(EntityTimeSeriesObservation.observed_at).desc()
            )
        ).all()
    )


def latest_report_value(rows: Iterable[EntityTimeSeriesObservation]) -> Any:
    """The value a property holds given its rows at ONE latest effective instant.

    Native observations are separate governed rows, so several can hold at
    that instant at once (a person who is both an athlete and a student).
    The most recent report of the instant (newest ``observed_at``) is taken
    whole; an older report of the same instant is superseded, not added.
    One distinct value is returned as itself, several as a list in a stable
    order. The shadow and the snapshot read both answer through this, so a
    property never shows one value on the card and another on the profile.
    """

    report = list(rows)
    if not report:
        return None
    newest = max(row.observed_at for row in report)
    distinct: dict[str, Any] = {}
    for row in report:
        if row.observed_at == newest:
            distinct.setdefault(json.dumps(row.value, sort_keys=True, default=str), row.value)
    if len(distinct) == 1:
        return next(iter(distinct.values()))
    return [distinct[key] for key in sorted(distinct)]


def _paired_by_lineage(
    rows: Iterable[EntityTimeSeriesObservation],
    *,
    lat_property: str,
    lon_property: str,
) -> tuple[list[tuple[EntityTimeSeriesObservation, EntityTimeSeriesObservation]], int]:
    """Pairs on the complete lineage identity, and how many rows found no pair.

    Matching times alone are not enough: two sources can report different
    axes at the same instant, and joining them would manufacture a coordinate
    neither source asserted.
    """

    by_lineage: dict[tuple[Any, ...], list[EntityTimeSeriesObservation]] = defaultdict(list)
    for row in rows:
        by_lineage[_pair_key(row)].append(row)
    paired: list[tuple[EntityTimeSeriesObservation, EntityTimeSeriesObservation]] = []
    seen_pair_ids: set[tuple[uuid.UUID, uuid.UUID]] = set()
    unpaired = 0
    for group in by_lineage.values():
        pair = _unique_pair(group, lat_property=lat_property, lon_property=lon_property)
        if pair is None:
            unpaired += len(group)
            continue
        pair_ids = (pair[0].id, pair[1].id)
        if pair_ids in seen_pair_ids:
            continue
        seen_pair_ids.add(pair_ids)
        paired.append(pair)
    return paired, unpaired


def _pair_key(
    row: EntityTimeSeriesObservation,
) -> tuple[Any, ...]:
    return (
        row.valid_from or row.observed_at,
        row.valid_to,
        row.observed_at,
        row.actor_id,
        _locator_key(row.source_locator),
    )


def _unique_pair(
    rows: list[EntityTimeSeriesObservation],
    *,
    lat_property: str,
    lon_property: str,
) -> tuple[EntityTimeSeriesObservation, EntityTimeSeriesObservation] | None:
    latitudes = _unique_axis(rows, lat_property)
    longitudes = _unique_axis(rows, lon_property)
    if len(latitudes) != 1 or len(longitudes) != 1:
        return None
    latitude = latitudes[0]
    longitude = longitudes[0]
    if latitude.valid_to != longitude.valid_to:
        return None
    return latitude, longitude


def _unique_axis(
    rows: list[EntityTimeSeriesObservation],
    property_name: str,
) -> list[EntityTimeSeriesObservation]:
    by_value: dict[str, EntityTimeSeriesObservation] = {}
    for row in rows:
        if row.property_name != property_name:
            continue
        key = json.dumps(row.value, sort_keys=True, separators=(",", ":"), default=str)
        incumbent = by_value.get(key)
        if incumbent is None or str(row.id) > str(incumbent.id):
            by_value[key] = row
    return list(by_value.values())


def _intersects(
    row: EntityTimeSeriesObservation,
    *,
    start: datetime,
    end: datetime,
) -> bool:
    effective = row.valid_from or row.observed_at
    if row.valid_from is None:
        return start <= effective <= end
    return effective <= end and (row.valid_to is None or row.valid_to >= start)


def _coerce_position(lat_value: Any, lon_value: Any) -> tuple[float, float] | None:
    try:
        lat = float(lat_value)
        lon = float(lon_value)
    except (TypeError, ValueError):
        return None
    if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
        return None
    if not (math.isfinite(lat) and math.isfinite(lon)):
        return None
    return lat, lon


def _locator_key(locator: dict[str, Any] | None) -> str:
    return json.dumps(locator, sort_keys=True, separators=(",", ":"), default=str)


def _combined_locator(
    latitude: EntityTimeSeriesObservation,
    longitude: EntityTimeSeriesObservation,
) -> dict[str, Any] | None:
    if latitude.source_locator == longitude.source_locator:
        return latitude.source_locator
    if latitude.source_locator is None and longitude.source_locator is None:
        return None
    return {
        "latitude": latitude.source_locator,
        "longitude": longitude.source_locator,
    }


__all__ = [
    "NativeGeoSeries",
    "latest_native_positions",
    "latest_observation_rows",
    "native_row_cap",
    "observations_statement",
    "read_native_geo_series",
]
