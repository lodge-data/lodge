"""Share active candidate geometry across a bounded background card batch."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from typing import Any, Mapping

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.ontology.branch_visibility import main_owned_sql
from backend.modules.ontology.entity_types.time_binding import TimeBinding
from backend.modules.ontology.geo.bindings import GeoBinding
from backend.modules.ontology.insights.entity_brief import ACTIVE_OPEN_ENDED_DAYS
from backend.modules.ontology.insights.freshness import ChangeHorizon, active_until_sql
from backend.modules.ontology.insights.nearby import (
    DEFAULT_RADIUS_KM,
    NEARBY_LIMIT,
    geometry_params,
    geometry_sql,
    logger,
    nearby_active,
    subject_geometry_sql,
)


def nearby_active_batch(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    subjects: Mapping[uuid.UUID, tuple[GeoBinding | None, Mapping[str, Any]]],
    geo_bindings: Mapping[str, GeoBinding],
    time_bindings: Mapping[str, TimeBinding],
    now: datetime,
    horizons: Mapping[uuid.UUID, ChangeHorizon] | None = None,
) -> dict[uuid.UUID, dict[str, Any]]:
    """Use the same centroids, distances, counts and per-type caps as a live read.

    Only the caller-invariant refresh supplies unscreened subject properties.
    The brief still screens returned hits. A malformed geometry or unavailable
    PostGIS falls back to independent reads so one subject cannot spoil others.
    ``horizons`` receive each subject's own first lapse, as a live read reports it.
    """
    out: dict[uuid.UUID, dict[str, Any]] = {
        key: {"radius_km": DEFAULT_RADIUS_KM, "available": True, "active": [], "total": 0}
        for key in subjects
    }
    selects: list[str] = []
    parameters: dict[str, Any] = {
        "project_id": project_id,
        "tenant_id": tenant_id,
        "now": now,
        "open_since": now - timedelta(days=ACTIVE_OPEN_ENDED_DAYS),
        "radius_m": DEFAULT_RADIUS_KM * 1000,
        "limit": NEARBY_LIMIT,
    }
    for index, (entity_id, (binding, properties)) in enumerate(subjects.items()):
        subject = subject_geometry_sql(binding, properties) if binding and properties else None
        if subject is None:
            continue
        expression, values = subject
        prefix = f"subject_{index}_"
        for name, value in values.items():
            expression = expression.replace(f":{name}", f":{prefix}{name}")
            parameters[f"{prefix}{name}"] = value
        parameters[f"{prefix}id"] = entity_id
        selects.append(f"SELECT CAST(:{prefix}id AS uuid) AS id, {expression} AS g")
    if not selects:
        return out
    for kind in sorted(time_bindings):
        binding = geo_bindings.get(kind)
        if binding is None:
            continue
        position = geometry_sql(binding, alias="o")
        if position is None:
            continue
        sql = f"""
            WITH subjects AS MATERIALIZED ({" UNION ALL ".join(selects)}),
            placed AS MATERIALIZED (
                SELECT o.id, o.canonical_name, o.valid_to, o.valid_from, {position} AS g
                FROM entities o
                WHERE o.project_id = :project_id
                  AND o.tenant_id IS NOT DISTINCT FROM :tenant_id
                  AND o.archived_at IS NULL
                  AND {main_owned_sql("o", table="entities")}
                  AND o.entity_type = :entity_type
                  AND (o.valid_to > :now OR (o.valid_to IS NULL AND o.valid_from > :open_since))
            )
            SELECT me.id, hit.* FROM subjects me CROSS JOIN LATERAL (
                SELECT placed.id, placed.canonical_name, placed.valid_to,
                       ST_Distance(me.g, placed.g) / 1000.0 AS km, count(*) OVER () AS total,
                       min({active_until_sql("placed")}) OVER () AS changes_at
                FROM placed
                WHERE placed.id <> me.id AND ST_DWithin(me.g, placed.g, :radius_m)
                ORDER BY km LIMIT :limit
            ) hit
        """
        try:
            with session.begin_nested():
                found = session.execute(
                    text(sql), {**parameters, **geometry_params(binding), "entity_type": kind}
                ).all()
        except DBAPIError as exc:
            logger.info("Batch proximity uses individual reads: %s", type(exc).__name__)
            return {
                entity_id: nearby_active(
                    session,
                    entity_id=entity_id,
                    project_id=project_id,
                    tenant_id=tenant_id,
                    subject_binding=subject_binding,
                    subject_properties=properties,
                    geo_bindings=geo_bindings,
                    time_bindings=time_bindings,
                    now=now,
                    changes=horizons.get(entity_id) if horizons is not None else None,
                )
                for entity_id, (subject_binding, properties) in subjects.items()
            }
        counted: set[uuid.UUID] = set()
        for subject_id, row_id, name, ends, km, total, changes_at in found:
            value = out[subject_id]
            if subject_id not in counted:
                value["total"] += int(total or 0)
                if horizons is not None:
                    horizons[subject_id].note(changes_at)
                counted.add(subject_id)
            value["active"].append(
                {
                    "id": str(row_id),
                    "name": name,
                    "entity_type": kind,
                    "km": round(float(km), 1),
                    "ends": ends.isoformat() if ends else None,
                }
            )
    for value in out.values():
        value["active"].sort(key=lambda row: row["km"])
        value["active"] = value["active"][:NEARBY_LIMIT]
    return out
