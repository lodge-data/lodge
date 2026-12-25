"""Complete worker execution for an authorized map space-time search."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from fastapi.encoders import jsonable_encoder
from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.geo_space_time_searches import GeoSpaceTimeSearchRun
from backend.models.projects.projects import Project
from backend.modules.ontology.geo.polygon import decode_request_polygon
from backend.modules.ontology.geo.track_bindings import geo_track_bindings_for_project
from backend.modules.ontology.timeseries.sql import TimeSeriesReadError
from backend.modules.ontology.timeseries.track import EntityTrack, read_entity_track


def execute_space_time_search(session: Session, *, run_id: uuid.UUID) -> None:
    run = session.get(GeoSpaceTimeSearchRun, run_id)
    if run is None or run.status != "queued":
        return
    project = session.get(Project, run.project_id)
    if project is None or project.tenant_id != run.tenant_id:
        _fail(session, run, "Project is unavailable")
        return
    request = run.request
    try:
        polygon = decode_request_polygon(request["polygon"]).geometry
        start = datetime.fromisoformat(str(request["start"]).replace("Z", "+00:00"))
        end = datetime.fromisoformat(str(request["end"]).replace("Z", "+00:00"))
        granularity = str(request["granularity"])
    except (KeyError, TypeError, ValueError) as exc:
        _fail(session, run, f"Stored search request is invalid: {exc}")
        return
    run.status = "running"
    _progress(session, run, completed=0, total=len(run.candidate_entity_ids), stage="searching")
    bindings = geo_track_bindings_for_project(
        session, project_id=project.id, tenant_id=project.tenant_id
    )
    results: list[dict[str, Any]] = []
    try:
        for index, raw_entity_id in enumerate(run.candidate_entity_ids, start=1):
            session.refresh(run, attribute_names=["cancel_requested_at", "status"])
            if run.cancel_requested_at is not None or run.status == "cancelled":
                run.status = "cancelled"
                run.progress = {
                    "stage": "cancelled",
                    "completed": index - 1,
                    "total": len(run.candidate_entity_ids),
                }
                session.add(run)
                return
            entity = session.get(Entity, uuid.UUID(raw_entity_id))
            if (
                entity is None
                or entity.project_id != project.id
                or entity.tenant_id != project.tenant_id
                or entity.archived_at is not None
                or entity.entity_type not in bindings
            ):
                raise ValueError("An authorized search candidate is no longer available")
            track = read_entity_track(
                session,
                entity_id=entity.id,
                entity_type=entity.entity_type,
                binding=bindings[entity.entity_type],
                tenant_id=project.tenant_id,
                project_id=project.id,
                start=start,
                end=end,
                granularity=granularity,  # type: ignore[arg-type]
            )
            if track.status == "over_budget":
                raise ValueError(
                    f"{entity.canonical_name or entity.id} exceeds the point budget; "
                    f"retry with {track.suggested_granularity or 'a coarser granularity'}"
                )
            intervals = track_region_intervals(track, polygon)
            if intervals:
                results.append(
                    {
                        "entity_id": str(entity.id),
                        "entity_name": entity.canonical_name,
                        "entity_type": entity.entity_type,
                        "intervals": jsonable_encoder(intervals),
                    }
                )
            if index == len(run.candidate_entity_ids) or index % 10 == 0:
                _progress(
                    session,
                    run,
                    completed=index,
                    total=len(run.candidate_entity_ids),
                    stage="searching",
                )
    except (TimeSeriesReadError, ValueError) as exc:
        _fail(session, run, str(exc))
        return
    run.results = results
    run.status = "succeeded"
    run.error = None
    run.progress = {
        "stage": "succeeded",
        "completed": len(run.candidate_entity_ids),
        "total": len(run.candidate_entity_ids),
    }
    session.add(run)


def track_region_intervals(track: EntityTrack, geometry: Any) -> list[dict[str, Any]]:
    from shapely.geometry import LineString, Point

    intervals: list[dict[str, Any]] = []
    for segment in track.segments:
        active_start: datetime | None = None
        active_focus: tuple[float, float] | None = None
        last_time: datetime | None = None
        observed_inside = 0
        for index, point in enumerate(segment.points):
            inside = bool(geometry.intersects(Point(point.lon, point.lat)))
            crossed = False
            crossing_focus: tuple[float, float] | None = None
            if index > 0:
                previous = segment.points[index - 1]
                line = LineString([(previous.lon, previous.lat), (point.lon, point.lat)])
                crossed = bool(geometry.intersects(line))
                if crossed:
                    crossing = geometry.intersection(line).representative_point()
                    crossing_focus = (crossing.x, crossing.y)
            met = inside or crossed
            if met and active_start is None:
                active_start = (
                    segment.points[max(0, index - 1)].timestamp if crossed else point.timestamp
                )
                active_focus = (point.lon, point.lat) if inside else crossing_focus
            if met:
                last_time = point.timestamp
                observed_inside += int(inside)
            elif active_start is not None and last_time is not None:
                intervals.append(
                    _region_interval(active_start, last_time, observed_inside, active_focus)
                )
                active_start = None
                active_focus = None
                last_time = None
                observed_inside = 0
        if active_start is not None and last_time is not None:
            intervals.append(
                _region_interval(active_start, last_time, observed_inside, active_focus)
            )
    return intervals


def _region_interval(
    start: datetime, end: datetime, inside: int, focus: tuple[float, float] | None
) -> dict[str, Any]:
    return {
        "start": start,
        "end": end,
        "inside_observations": inside,
        "precision": "observed" if inside else "bracketed_crossing",
        "focus": ({"longitude": focus[0], "latitude": focus[1]} if focus else None),
    }


def _progress(
    session: Session,
    run: GeoSpaceTimeSearchRun,
    *,
    completed: int,
    total: int,
    stage: str,
) -> None:
    run.progress = {"stage": stage, "completed": completed, "total": total}
    session.add(run)
    session.commit()
    session.refresh(run)


def _fail(session: Session, run: GeoSpaceTimeSearchRun, error: str) -> None:
    run.status = "failed"
    run.error = error[:2000]
    run.progress = {**dict(run.progress or {}), "stage": "failed"}
    session.add(run)


__all__ = ["execute_space_time_search", "track_region_intervals"]
