"""Serialization of entity tracks and planned route segments for the geo track reads."""

from __future__ import annotations

import logging
import uuid
from datetime import datetime
from typing import Any

from fastapi import status
from sqlmodel import Session, col, select

from backend.core.ontology.branch_visibility import is_owned_by
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operations import OntologyOperationRun
from backend.modules.ontology.route_planning.trajectory import (
    PlannedTrajectoryError,
    planned_trajectory,
)
from backend.modules.ontology.timeseries.track import EntityTrack

logger = logging.getLogger(__name__)


TRACK_ERROR_STATUS = {
    "bad_request": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "gone": status.HTTP_410_GONE,
    "query_failed": status.HTTP_503_SERVICE_UNAVAILABLE,
    "not_found": status.HTTP_404_NOT_FOUND,
}


def track_payload(track: EntityTrack, *, entity_name: str | None = None) -> dict[str, Any]:
    """Serialize observed points and source-supplied path geometry."""

    payload = {
        "entity_id": str(track.entity_id),
        "entity_type": track.entity_type,
        "status": track.status,
        "granularity": track.granularity,
        "point_count": track.point_count,
        "point_budget": track.point_budget,
        "suggested_granularity": track.suggested_granularity,
        "segments": [
            {
                "datatable_id": (
                    str(segment.datatable_id) if segment.datatable_id is not None else None
                ),
                "source_kind": segment.source_kind,
                "source_id": segment.source_id or str(segment.datatable_id),
                "identity_filter_key": segment.identity_filter_key,
                "out_of_range_points": segment.out_of_range_points,
                "unpaired_points": segment.unpaired_points,
                "points": [[point.timestamp, point.lon, point.lat] for point in segment.points],
                "validity_points": [
                    {
                        "valid_from": point.valid_from,
                        "valid_to": point.valid_to,
                        "observed_at": point.observed_at,
                        "lon": point.lon,
                        "lat": point.lat,
                        "latitude_observation_id": str(point.latitude_observation_id),
                        "longitude_observation_id": str(point.longitude_observation_id),
                        "latitude_evidence": point.latitude_evidence,
                        "longitude_evidence": point.longitude_evidence,
                        "source_locator": point.source_locator,
                    }
                    for point in segment.validity_points
                ],
                "paths": [
                    {
                        "provenance": path.provenance,
                        "start": path.start,
                        "end": path.end,
                        "coordinates": [list(vertex) for vertex in path.coordinates],
                    }
                    for path in segment.paths
                ],
            }
            for segment in track.segments
        ],
    }
    if entity_name is not None:
        payload["entity_name"] = entity_name
    return payload


def planned_segment_payload(
    session: Session,
    entity: Entity,
    *,
    start: datetime,
    end: datetime,
    operation_run: OntologyOperationRun | None = None,
) -> dict[str, Any] | None:
    """Serialize an operation-attested road plan without calling it telemetry.

    Entity properties are editable ontology data, so a ``road_backed`` flag is
    not proof that geometry came from a router. The successful operation result
    is the authority; every movement-bearing field must still match it.
    """

    route = (entity.properties or {}).get("planned_route")
    if not isinstance(route, dict):
        return None
    try:
        operation_run_id = uuid.UUID(str(route.get("operation_run_id") or ""))
    except ValueError:
        return None
    run = operation_run or session.get(OntologyOperationRun, operation_run_id)
    if (
        run is None
        or run.id != operation_run_id
        or run.status != "succeeded"
        or run.project_id != entity.project_id
        or run.tenant_id != entity.tenant_id
        or not is_owned_by(entity, run.project_branch_id, session)
    ):
        return None
    result = (run.result or {}).get("route_planning")
    if not isinstance(result, dict) or route.get("provider") != result.get("provider"):
        return None
    planned_routes = result.get("routes")
    if not isinstance(planned_routes, list):
        return None
    authoritative = next(
        (
            candidate
            for candidate in planned_routes
            if isinstance(candidate, dict)
            and isinstance(candidate.get("resource"), dict)
            and candidate["resource"].get("id") == str(entity.id)
        ),
        None,
    )
    if authoritative is None:
        return None
    movement_fields = (
        "geometry",
        "stops",
        "scheduled_start_at",
        "scheduled_end_at",
        "distance_meters",
        "duration_seconds",
        "road_backed",
    )
    if any(route.get(field) != authoritative.get(field) for field in movement_fields):
        logger.warning("Ignoring modified planned route for entity %s", entity.id)
        return None

    try:
        trajectory = planned_trajectory(
            route,
            window_start=start,
            window_end=end,
        )
    except PlannedTrajectoryError as exc:
        logger.warning("Ignoring invalid planned route for entity %s: %s", entity.id, exc)
        return None
    if trajectory is None:
        return None
    return {
        "plan_id": trajectory.plan_id,
        "provider": trajectory.provider,
        "points": [[point.timestamp, point.lon, point.lat] for point in trajectory.points],
    }


def planned_operation_runs(
    session: Session,
    entities: list[Entity],
) -> dict[uuid.UUID, OntologyOperationRun]:
    """Load every attesting operation run for a response in one query."""

    run_ids_by_entity: dict[uuid.UUID, uuid.UUID] = {}
    for entity in entities:
        route = (entity.properties or {}).get("planned_route")
        if not isinstance(route, dict):
            continue
        try:
            run_ids_by_entity[entity.id] = uuid.UUID(str(route.get("operation_run_id") or ""))
        except ValueError:
            continue
    if not run_ids_by_entity:
        return {}
    statement = select(OntologyOperationRun).where(
        col(OntologyOperationRun.id).in_(tuple(run_ids_by_entity.values())),
        OntologyOperationRun.project_id == entities[0].project_id,
    )
    if entities[0].tenant_id is None:
        statement = statement.where(col(OntologyOperationRun.tenant_id).is_(None))
    else:
        statement = statement.where(col(OntologyOperationRun.tenant_id) == entities[0].tenant_id)
    runs = session.exec(statement).all()
    by_id = {run.id: run for run in runs}
    return {
        entity_id: by_id[run_id]
        for entity_id, run_id in run_ids_by_entity.items()
        if run_id in by_id
    }


__all__ = [
    "TRACK_ERROR_STATUS",
    "planned_operation_runs",
    "planned_segment_payload",
    "track_payload",
]
