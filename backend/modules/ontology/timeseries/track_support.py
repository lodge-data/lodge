"""Shared source-group and source-cell helpers for the geographic reader."""

from __future__ import annotations

import math
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from sqlmodel import Session

from backend.core.geometry_values import parse_geometry_value
from backend.models.knowledge.entity_type_definitions import GEO_TRACK_PROVENANCE_SUPPLIED
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import EntityTimeSeriesPropertyRef
from backend.modules.ontology.geo.track_bindings import GeoTrackBinding
from backend.modules.ontology.timeseries.catalog import list_entity_timeseries_refs
from backend.modules.ontology.timeseries.sql import (
    TimeSeriesReadError,
    build_identity_where,
    safe_identifier,
    timestamp_expression,
)
from backend.modules.ontology.timeseries.track_models import TrackPath


@dataclass(frozen=True)
class SourceGroup:
    """One source record resolved to the columns a single query needs."""

    mapping_id: uuid.UUID
    datatable_id: uuid.UUID
    identity_filter_key: str
    identity_filter: dict[str, Any]
    timestamp_column: str
    lat_column: str
    lon_column: str
    path_column: str | None


def build_source_groups(
    session: Session,
    *,
    entity_id: uuid.UUID,
    binding: GeoTrackBinding,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
) -> list[SourceGroup]:
    wanted = {binding.lat_property, binding.lon_property}
    if binding.path_property:
        wanted.add(binding.path_property)
    refs = list_entity_timeseries_refs(
        session,
        entity_ids=[entity_id],
        project_id=project_id,
        tenant_id=tenant_id,
        property_names=wanted,
    ).get(entity_id, [])

    by_source: dict[tuple[uuid.UUID, uuid.UUID, str], dict[str, EntityTimeSeriesPropertyRef]] = {}
    for ref in refs:
        by_source.setdefault((ref.mapping_id, ref.datatable_id, ref.identity_filter_key or ""), {})[
            ref.property_name
        ] = ref

    groups: list[SourceGroup] = []
    for (mapping_id, datatable_id, identity_key), by_property in sorted(
        by_source.items(), key=lambda item: (str(item[0][0]), str(item[0][1]), item[0][2])
    ):
        lat_ref = by_property.get(binding.lat_property)
        lon_ref = by_property.get(binding.lon_property)
        if lat_ref is None or lon_ref is None:
            continue
        if lat_ref.timestamp_column != lon_ref.timestamp_column:
            continue
        path_ref = by_property.get(binding.path_property) if binding.path_property else None
        if path_ref is not None and path_ref.timestamp_column != lat_ref.timestamp_column:
            path_ref = None
        groups.append(
            SourceGroup(
                mapping_id=mapping_id,
                datatable_id=datatable_id,
                identity_filter_key=identity_key,
                identity_filter=dict(lat_ref.identity_filter or {}),
                timestamp_column=lat_ref.timestamp_column,
                lat_column=lat_ref.value_column,
                lon_column=lon_ref.value_column,
                path_column=path_ref.value_column if path_ref is not None else None,
            )
        )
    return groups


def group_sql_parts(
    session: Session,
    *,
    group: SourceGroup,
) -> tuple[DataTable, str, str, list[Any]]:
    datatable = session.get(DataTable, group.datatable_id)
    if datatable is None or datatable.archived_at is not None:
        raise TimeSeriesReadError("gone", "The DataTable backing this track is gone.")
    ts_col = safe_identifier(group.timestamp_column, kind="timestamp column")
    ts_expr = timestamp_expression(datatable, ts_col)
    where_clauses = [f"{ts_expr} >= ?", f"{ts_expr} <= ?"]
    params: list[Any] = []
    identity_clause, identity_params = build_identity_where(group.identity_filter)
    if identity_clause:
        where_clauses.append(identity_clause)
        params.extend(identity_params)
    return datatable, ts_expr, " AND ".join(where_clauses), params


def utc_track_timestamp(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def supplied_path(value: Any, *, timestamp: datetime) -> TrackPath | None:
    geometry = parse_geometry_value(value, require_shapely=False)
    if geometry is None:
        return None
    geom_type = getattr(geometry, "geom_type", "")
    if geom_type == "LineString":
        parts = [geometry]
    elif geom_type == "MultiLineString":
        parts = list(getattr(geometry, "geoms", []))
    else:
        return None
    coordinates: list[tuple[float, float]] = []
    for part in parts:
        for x, y in part.coords:
            lon = float(x)
            lat = float(y)
            if not math.isfinite(lon) or not math.isfinite(lat):
                return None
            if lat < -90.0 or lat > 90.0 or lon < -180.0 or lon > 180.0:
                return None
            coordinates.append((lon, lat))
        if len(coordinates) > 10_000:
            return None
    if len(coordinates) < 2:
        return None
    return TrackPath(
        provenance=GEO_TRACK_PROVENANCE_SUPPLIED,
        start=timestamp,
        end=timestamp,
        coordinates=coordinates,
    )


__all__ = [
    "SourceGroup",
    "build_source_groups",
    "group_sql_parts",
    "supplied_path",
    "utc_track_timestamp",
]
