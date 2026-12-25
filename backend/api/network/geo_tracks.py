"""Access-governed trajectory reads for named ontology entities.

Tracks are addressed by entity id rather than viewport. A path intersects far
more boxes than a point, so a caller-selected bounding box would be a stronger
positional oracle than the region-selection surface. This module keeps the
named-entity authorization boundary beside the temporal request contract and
serialization that future playback reads extend.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlmodel import Session, col, select

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    parse_actor,
    verify_project_capability,
    verify_project_export_controls,
)
from backend.api.network.geo_temporal_contract import require_geo_replay_window
from backend.api.network.geo_track_payloads import (
    TRACK_ERROR_STATUS,
    planned_operation_runs,
    planned_segment_payload,
    track_payload,
)
from backend.api.ontology.entity_ref_reads import resolve_selected_ids
from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.core.ops.audit_log import record_event
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import GEO_TRACK_PROVENANCES
from backend.models.knowledge.geo_space_time_searches import GeoSpaceTimeSearchRun
from backend.models.projects.projects import Project
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.geo.polygon import (
    PolygonError,
    PolygonSupportUnavailableError,
    decode_request_polygon,
)
from backend.modules.ontology.geo.track_bindings import geo_track_bindings_for_project
from backend.modules.ontology.timeseries.service import Granularity
from backend.modules.ontology.timeseries.sql import TimeSeriesReadError
from backend.modules.ontology.timeseries.track import (
    GEO_TRACK_POINT_BUDGET,
    EntityTrack,
    granularity_for_span,
    read_entity_track,
)
from backend.modules.permissions.data_access.record_admission import hidden_ids

router = APIRouter()
logger = logging.getLogger(__name__)

# A cap on the question, not on the answer. Each named entity can require a
# separate bounded DuckDB scan, so an unbounded id list is unbounded work.
GEO_TRACK_ENTITY_CAP = 200
GEO_SPACE_TIME_ENTITY_CAP = 500


class GeoTracksRequest(BaseModel):
    """Which named assets moved over a window and at which resolution."""

    project_id: uuid.UUID
    entity_ids: list[uuid.UUID] = Field(min_length=1, max_length=GEO_TRACK_ENTITY_CAP)
    start: datetime
    end: datetime
    granularity: Granularity = "raw"


class GeoSpaceTimeSearchRequest(BaseModel):
    project_id: uuid.UUID
    polygon: dict[str, Any]
    start: datetime
    end: datetime
    granularity: Granularity = "raw"
    entity_types: list[str] = Field(default_factory=list, max_length=100)


@router.post("/geo/tracks")
def post_geo_tracks(
    body: GeoTracksRequest,
    user: AuthUser = Depends(get_current_user),
) -> dict[str, Any]:
    """Return complete observed motion for the visible named entities.

    Entities the caller may not read (or, on a public read, may not see
    released) are omitted before any track data is read. An
    over-budget entity returns its real count and a guaranteed coarser
    granularity with no partial segments; a prefix would falsely claim that
    the asset stopped at the response boundary.
    """

    require_geo_replay_window(body.start, body.end)
    with get_session() as session:
        verify_project_capability(session, body.project_id, user, "ontology.data.read")
        verify_project_export_controls(
            session,
            body.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
        )
        project = session.get(Project, body.project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="Project not found")

        # One resolver call: a merged-away id reads as its survivor, and a deleted or
        # unreadable id matches no row.
        requested = resolve_selected_ids(
            session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_ids=list(dict.fromkeys(body.entity_ids)),
        )
        entities = list(
            session.exec(
                select(Entity)
                .where(col(Entity.id).in_(tuple(requested)))
                .where(col(Entity.project_id) == project.id)
                .where(col(Entity.archived_at).is_(None))
            ).all()
        )
        entities = [entity for entity in entities if entity.tenant_id == project.tenant_id]

        hidden = hidden_ids(session, project.id, AssetKind.ENTITY, [row.id for row in entities])
        entities = [entity for entity in entities if entity.id not in hidden]

        bindings = geo_track_bindings_for_project(
            session,
            project_id=project.id,
            tenant_id=project.tenant_id,
        )
        planned_runs = planned_operation_runs(session, entities)
        tracks: list[dict[str, Any]] = []
        try:
            # One bucket size for the whole answer, chosen so the window fits
            # the scan cap. The response names it, so a client that asked for
            # raw and got day knows what it is drawing.
            granularity = granularity_for_span(body.granularity, body.end - body.start)
            for entity in sorted(entities, key=lambda row: str(row.id)):
                track = read_entity_track(
                    session,
                    entity_id=entity.id,
                    entity_type=entity.entity_type,
                    binding=bindings.get(entity.entity_type),
                    tenant_id=project.tenant_id,
                    project_id=project.id,
                    start=body.start,
                    end=body.end,
                    granularity=granularity,
                )
                payload = track_payload(track, entity_name=entity.canonical_name)
                planned = planned_segment_payload(
                    session,
                    entity,
                    start=body.start,
                    end=body.end,
                    operation_run=planned_runs.get(entity.id),
                )
                if planned is not None:
                    payload["planned_segments"] = [planned]
                tracks.append(payload)
        except TimeSeriesReadError as exc:
            raise HTTPException(
                status_code=TRACK_ERROR_STATUS.get(exc.kind, 400),
                detail=exc.detail,
            ) from exc

        return {
            "entity_ids": [track["entity_id"] for track in tracks],
            "tracks": tracks,
            "start": body.start,
            "end": body.end,
            "granularity": granularity,
            "entity_cap": GEO_TRACK_ENTITY_CAP,
            "point_budget": GEO_TRACK_POINT_BUDGET,
            "provenances": list(GEO_TRACK_PROVENANCES),
        }


@router.post("/geo/space-time-search", status_code=status.HTTP_202_ACCEPTED)
def post_geo_space_time_search(
    body: GeoSpaceTimeSearchRequest,
    user: AuthUser = Depends(get_current_user),
) -> dict[str, Any]:
    """Freeze an authorized candidate set and queue its complete region scan."""

    require_geo_replay_window(body.start, body.end)
    try:
        decode_request_polygon(body.polygon)
    except PolygonError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except PolygonSupportUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    try:
        granularity = granularity_for_span(body.granularity, body.end - body.start)
    except TimeSeriesReadError as exc:
        raise HTTPException(
            status_code=TRACK_ERROR_STATUS.get(exc.kind, 400), detail=exc.detail
        ) from exc

    with get_session() as session:
        verify_project_capability(session, body.project_id, user, "ontology.data.read")
        verify_project_export_controls(
            session,
            body.project_id,
            user=user,
            operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
        )
        project = session.get(Project, body.project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="Project not found")
        bindings = geo_track_bindings_for_project(
            session, project_id=project.id, tenant_id=project.tenant_id
        )
        allowed_types = set(bindings)
        requested_types = {value for value in body.entity_types if value}
        if requested_types:
            allowed_types &= requested_types
        if not allowed_types:
            entities = []
        else:
            entities = list(
                session.exec(
                    select(Entity)
                    .where(col(Entity.project_id) == project.id)
                    .where(col(Entity.entity_type).in_(tuple(sorted(allowed_types))))
                    .where(col(Entity.archived_at).is_(None))
                    .limit(GEO_SPACE_TIME_ENTITY_CAP + 1)
                ).all()
            )
            entities = [row for row in entities if row.tenant_id == project.tenant_id]

        if len(entities) > GEO_SPACE_TIME_ENTITY_CAP:
            raise HTTPException(
                status_code=422,
                detail=(
                    f"Search covers more than {GEO_SPACE_TIME_ENTITY_CAP} tracked objects; "
                    "filter object types or narrow the investigation first."
                ),
            )

        hidden = hidden_ids(session, project.id, AssetKind.ENTITY, [row.id for row in entities])
        visible = [row for row in entities if row.id not in hidden]
        run = GeoSpaceTimeSearchRun(
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=current_project_branch_id(),
            created_by=parse_actor(user),
            request={
                "polygon": body.polygon,
                "start": body.start.isoformat(),
                "end": body.end.isoformat(),
                "granularity": granularity,
                "entity_types": sorted(requested_types),
            },
            candidate_entity_ids=[str(row.id) for row in visible],
            progress={"stage": "queued", "completed": 0, "total": len(visible)},
        )
        session.add(run)
        record_event(
            session=session,
            event_type="geo.space_time_search.create",
            actor=user,
            target_type="geo_space_time_search",
            target_id=str(run.id),
            details={"project_id": str(run.project_id), "candidate_count": len(visible)},
            required=True,
        )
        session.refresh(run)
        from backend.workers.geo_space_time_search import run_geo_space_time_search

        try:
            run_geo_space_time_search.send(
                str(run.id), str(run.project_branch_id) if run.project_branch_id else None
            )
        except Exception:
            logger.exception("Could not enqueue space-time search run_id=%s", run.id)
            run.status = "failed"
            run.error = "The search worker is unavailable"
            run.progress = {**dict(run.progress or {}), "stage": "failed"}
            session.add(run)
            record_event(
                session=session,
                event_type="geo.space_time_search.enqueue",
                actor=user,
                target_type="geo_space_time_search",
                target_id=str(run.id),
                outcome="failure",
                details={"project_id": str(run.project_id)},
                required=True,
            )
            session.refresh(run)
        return _space_time_run_response(run)


@router.get("/geo/space-time-search/{run_id}")
def get_geo_space_time_search(
    run_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> dict[str, Any]:
    with get_session() as session:
        run = session.get(GeoSpaceTimeSearchRun, run_id)
        if run is None:
            raise HTTPException(status_code=404, detail="Search not found")
        verify_project_capability(session, run.project_id, user, "ontology.data.read")
        verify_project_export_controls(
            session,
            run.project_id,
            user=user,
            operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
        )
        if run.project_branch_id != current_project_branch_id():
            raise HTTPException(status_code=404, detail="Search not found")
        return _visible_space_time_run_response(session, run=run)


@router.post("/geo/space-time-search/{run_id}/cancel")
def cancel_geo_space_time_search(
    run_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> dict[str, Any]:
    from backend.models.base import utcnow

    with get_session() as session:
        run = session.get(GeoSpaceTimeSearchRun, run_id)
        if run is None:
            raise HTTPException(status_code=404, detail="Search not found")
        # Matches the create and read routes of this same workflow, both
        # ontology.data.read: a member who may START a space-time search must be
        # able to STOP it. The editor gate this replaces meant any ordinary
        # member could launch a search and then not cancel their own job. The
        # real authority here is ownership, enforced below -- only the run's
        # creator may cancel it, whatever their project role.
        verify_project_capability(session, run.project_id, user, "ontology.data.read")
        # This route RETURNS the run, so it discloses persisted evidence and must
        # be gated exactly like the read route: same export-control operation,
        # same visibility recheck at the bottom. Without both, a cancel on an
        # already-succeeded run returned run.results in full while the read route
        # would have refused or filtered it -- and widening this gate to every
        # project member is what made that reachable. Deliberate trade-off,
        # recorded rather than stumbled into: under an export-control hold a
        # member cannot cancel, because the alternative is a second path
        # returning this payload under weaker conditions than the read. Reading
        # the run is already blocked in that state.
        verify_project_export_controls(
            session,
            run.project_id,
            user=user,
            operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
        )
        if run.created_by != parse_actor(user):
            raise HTTPException(status_code=404, detail="Search not found")
        if run.project_branch_id != current_project_branch_id():
            raise HTTPException(status_code=404, detail="Search not found")
        # Idempotent on cancel_requested_at, not on status: a RUNNING run keeps
        # its status so the worker observes the request cooperatively, so without
        # this guard every repeated POST re-stamped the timestamp and appended
        # another required=True row to the audit chain.
        changed = run.cancel_requested_at is None and run.status in {"queued", "running"}
        if changed:
            run.cancel_requested_at = utcnow()
            if run.status == "queued":
                run.status = "cancelled"
                run.progress = {**dict(run.progress or {}), "stage": "cancelled"}
            session.add(run)
            record_event(
                session=session,
                event_type="geo.space_time_search.cancel",
                actor=user,
                target_type="geo_space_time_search",
                target_id=str(run.id),
                details={"project_id": str(run.project_id)},
                required=True,
            )
            session.refresh(run)
        response = _visible_space_time_run_response(session, run=run)
        session.commit()
        return response


def _track_region_intervals(track: EntityTrack, geometry: Any) -> list[dict[str, Any]]:
    from backend.modules.ontology.geo.space_time_search import track_region_intervals

    return track_region_intervals(track, geometry)


def _space_time_run_response(run: GeoSpaceTimeSearchRun) -> dict[str, Any]:
    return {
        "run_id": str(run.id),
        "status": run.status,
        "progress": run.progress,
        "error": run.error,
        "results": run.results,
        "entity_ids": [row["entity_id"] for row in run.results],
        "count": len(run.results),
        "searched": len(run.candidate_entity_ids),
    }


def _visible_space_time_run_response(
    session: Session, *, run: GeoSpaceTimeSearchRun
) -> dict[str, Any]:
    """The run's persisted evidence for the live entities the caller may read now."""

    candidate_ids = [uuid.UUID(value) for value in run.candidate_entity_ids]
    live = (
        session.exec(
            select(Entity.id)
            .where(col(Entity.id).in_(tuple(candidate_ids)))
            .where(col(Entity.project_id) == run.project_id)
            .where(col(Entity.tenant_id).is_not_distinct_from(run.tenant_id))
            .where(col(Entity.archived_at).is_(None))
        ).all()
        if candidate_ids
        else []
    )
    hidden = hidden_ids(session, run.project_id, AssetKind.ENTITY, live)
    visible_ids = {str(entity_id) for entity_id in live if entity_id not in hidden}
    response = _space_time_run_response(run)
    results = [row for row in run.results if row.get("entity_id") in visible_ids]
    response.update(
        results=results,
        entity_ids=[row["entity_id"] for row in results],
        count=len(results),
        searched=len(visible_ids),
    )
    return response


__all__ = [
    "GEO_SPACE_TIME_ENTITY_CAP",
    "GEO_TRACK_ENTITY_CAP",
    "GeoSpaceTimeSearchRequest",
    "GeoTracksRequest",
    "router",
]
