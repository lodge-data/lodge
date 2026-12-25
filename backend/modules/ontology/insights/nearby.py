"""What is active near an entity, by distance rather than by edge.

A hazard that arrives from a feed carries no relationship to the chokepoint
it sits beside; the ontology knows where both are, and that is enough. This
reads every timed, placed type through its own declared geo binding and
asks the database for the ones inside a radius whose window holds now.

PostGIS does the distance. A deployment without it gets ``available: False``
and an empty list rather than an error: proximity is one more thing the
brief knows, not something it needs.
"""

from __future__ import annotations

import json
import logging
import uuid
from datetime import datetime, timedelta
from typing import Any, Mapping, Optional

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, OperationalError, ProgrammingError
from sqlmodel import Session

from backend.core.ontology.branch_visibility import main_owned_sql
from backend.models.knowledge.entity_type_definitions import (
    GEO_BINDING_KIND_GEOJSON,
    GEO_BINDING_KIND_LAT_LON,
    GEO_BINDING_KIND_WKT,
)
from backend.modules.ontology.entity_types.time_binding import TimeBinding
from backend.modules.ontology.geo.bindings import GeoBinding
from backend.modules.ontology.insights.entity_brief import ACTIVE_OPEN_ENDED_DAYS
from backend.modules.ontology.insights.freshness import ChangeHorizon, active_until_sql

logger = logging.getLogger(__name__)

DEFAULT_RADIUS_KM = 300
NEARBY_LIMIT = 6


def geometry_sql(binding: GeoBinding, *, alias: str, params_prefix: str = "") -> Optional[str]:
    """The SQL that turns one row's declared position into a geography, or
    ``None`` for a kind this cannot read. The bound parameters are named
    ``geometry_property`` / ``lat_property`` / ``lon_property`` behind
    ``params_prefix``, so two bindings can share one statement."""

    props = f"{alias}.properties"
    geometry, lat, lon = (
        f":{params_prefix}geometry_property",
        f":{params_prefix}lat_property",
        f":{params_prefix}lon_property",
    )
    if binding.kind == GEO_BINDING_KIND_GEOJSON and binding.geometry_property:
        return f"ST_Centroid(ST_GeomFromGeoJSON({props}->>{geometry}))::geography"
    if binding.kind == GEO_BINDING_KIND_WKT and binding.geometry_property:
        return f"ST_Centroid(ST_GeomFromText({props}->>{geometry}, 4326))::geography"
    if binding.kind == GEO_BINDING_KIND_LAT_LON and binding.lat_property and binding.lon_property:
        return (
            f"ST_SetSRID(ST_MakePoint(({props}->>{lon})::float, "
            f"({props}->>{lat})::float), 4326)::geography"
        )
    return None


def geometry_params(binding: GeoBinding, *, params_prefix: str = "") -> dict[str, Any]:
    """The parameters ``geometry_sql`` binds for ``binding``."""

    return {
        f"{params_prefix}geometry_property": binding.geometry_property,
        f"{params_prefix}lat_property": binding.lat_property,
        f"{params_prefix}lon_property": binding.lon_property,
    }


def subject_geometry_sql(
    binding: GeoBinding, properties: Mapping[str, Any]
) -> tuple[str, dict[str, Any]] | None:
    """The subject's own position as SQL plus its parameters, read from its
    policy-screened properties, or ``None`` when it has none."""

    if (
        binding.kind in (GEO_BINDING_KIND_GEOJSON, GEO_BINDING_KIND_WKT)
        and binding.geometry_property
    ):
        raw = properties.get(binding.geometry_property)
        if raw is None:
            return None
        if binding.kind == GEO_BINDING_KIND_GEOJSON:
            payload = raw if isinstance(raw, str) else json.dumps(raw)
            return "ST_Centroid(ST_GeomFromGeoJSON(:subject_geometry))::geography", {
                "subject_geometry": payload
            }
        return "ST_Centroid(ST_GeomFromText(:subject_geometry, 4326))::geography", {
            "subject_geometry": str(raw)
        }
    if binding.kind == GEO_BINDING_KIND_LAT_LON and binding.lat_property and binding.lon_property:
        try:
            lat = float(properties.get(binding.lat_property))  # type: ignore[arg-type]
            lon = float(properties.get(binding.lon_property))  # type: ignore[arg-type]
        except (TypeError, ValueError):
            return None
        return "ST_SetSRID(ST_MakePoint(:subject_lon, :subject_lat), 4326)::geography", {
            "subject_lon": lon,
            "subject_lat": lat,
        }
    return None


def nearby_active(
    session: Session,
    *,
    entity_id: uuid.UUID,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    subject_binding: Optional[GeoBinding],
    subject_properties: Optional[Mapping[str, Any]],
    geo_bindings: Mapping[str, GeoBinding],
    time_bindings: Mapping[str, TimeBinding],
    now: datetime,
    radius_km: int = DEFAULT_RADIUS_KM,
    limit: int = NEARBY_LIMIT,
    changes: Optional[ChangeHorizon] = None,
) -> dict[str, Any]:
    """Active timed entities of every placed type within ``radius_km`` of
    the subject, nearest first. ``active`` follows the same rule as the
    brief's activity: a window that holds now, or an open-ended start inside
    the last fortnight. ``changes`` receives the first instant a hit within
    reach, listed or only counted, leaves that set."""

    out: dict[str, Any] = {"radius_km": radius_km, "available": True, "active": [], "total": 0}
    if subject_binding is None or not subject_properties:
        return out
    subject = subject_geometry_sql(subject_binding, subject_properties)
    if subject is None:
        return out
    subject_sql, subject_params = subject
    rows: list[dict[str, Any]] = []
    total = 0
    for entity_type, time_binding in sorted(time_bindings.items()):
        binding = geo_bindings.get(entity_type)
        if binding is None:
            continue
        position = geometry_sql(binding, alias="o")
        if position is None:
            continue
        params: dict[str, Any] = {
            **subject_params,
            "project_id": project_id,
            "tenant_id": tenant_id,
            "entity_type": entity_type,
            "self_id": entity_id,
            "now": now,
            "open_since": now - timedelta(days=ACTIVE_OPEN_ENDED_DAYS),
            "radius_m": radius_km * 1000,
            "limit": limit,
            "geometry_property": binding.geometry_property,
            "lat_property": binding.lat_property,
            "lon_property": binding.lon_property,
        }
        sql = f"""
            WITH me AS (SELECT {subject_sql} AS g),
            placed AS (
                SELECT o.id, o.canonical_name, o.valid_to, o.valid_from, {position} AS g
                FROM entities o
                WHERE o.project_id = :project_id
                  AND o.tenant_id IS NOT DISTINCT FROM :tenant_id
                  AND o.archived_at IS NULL
                  AND {main_owned_sql("o", table="entities")}
                  AND o.entity_type = :entity_type
                  AND o.id <> :self_id
                  AND (o.valid_to > :now OR (o.valid_to IS NULL AND o.valid_from > :open_since))
            )
            SELECT placed.id, placed.canonical_name, placed.valid_to,
                   ST_Distance(me.g, placed.g) / 1000.0 AS km,
                   count(*) OVER () AS total,
                   min({active_until_sql("placed")}) OVER () AS changes_at
            FROM placed, me
            WHERE ST_DWithin(me.g, placed.g, :radius_m)
            ORDER BY km
            LIMIT :limit
        """
        try:
            with session.begin_nested():
                found = session.execute(text(sql), params).all()
        except (ProgrammingError, OperationalError, DBAPIError) as exc:
            # No PostGIS, or a geometry the parser refused. Say so once and
            # carry on: the rest of the brief does not depend on this.
            logger.info(
                "nearby_active unavailable for %s: %s", entity_type, str(exc).splitlines()[0][:160]
            )
            out["available"] = False
            continue
        if found:
            total += int(found[0][4] or 0)
            if changes is not None:
                changes.note(found[0][5])
        for row_id, name, ends, km, _count, _changes_at in found:
            rows.append(
                {
                    "id": str(row_id),
                    "name": name,
                    "entity_type": entity_type,
                    "km": round(float(km), 1),
                    "ends": ends.isoformat() if ends is not None else None,
                }
            )
    rows.sort(key=lambda row: row["km"])
    out["active"] = rows[:limit]
    out["total"] = max(total, len(rows))
    return out
