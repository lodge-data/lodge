"""Access-governed replay of measured explored-space evidence."""

from __future__ import annotations

import base64
import uuid
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import and_, or_
from sqlmodel import col, select

from backend.api.auth import get_current_user
from backend.api.deps import get_session
from backend.api.network.site_model_access import _load_site_model
from backend.api.network.site_model_time import site_model_world_time
from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_scope import branch_scope_clause
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.spatial_coverage import SpatialCoverageEvidence
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.entity_survivors import foldable_members_of
from backend.modules.ontology.spatial.coverage_projection import (
    MAX_COVERAGE_PROJECTION_CELLS,
    MAX_COVERAGE_RESOLUTION_METRES,
    MIN_COVERAGE_RESOLUTION_METRES,
    CoverageProjectionLimitExceeded,
    CoverageRayEvidence,
    project_spatial_coverage,
)
from backend.modules.ontology.spatial.merged_identities import spatial_identity_fold
from backend.modules.permissions.data_access.public_embed import public_embed_hidden

router = APIRouter()
MAX_COVERAGE_PROJECTION_RAYS = 50_000


@router.get("/site-models/{model_id}/coverage-rays")
def list_site_model_coverage_rays(
    model_id: uuid.UUID,
    observed_after_epoch_seconds: float | None = None,
    observed_before_epoch_seconds: float | None = None,
    cursor: str | None = Query(default=None, max_length=256),
    limit: int = Query(default=500, ge=1, le=2_000),
    user: AuthUser = Depends(get_current_user),
) -> dict[str, Any]:
    """Return a complete bounded page of measured rays in world-time order."""

    observed_after = (
        site_model_world_time(observed_after_epoch_seconds)
        if observed_after_epoch_seconds is not None
        else None
    )
    observed_before = site_model_world_time(observed_before_epoch_seconds)
    if observed_after is not None and observed_after > observed_before:
        raise HTTPException(status_code=422, detail="Coverage window begins after it ends")
    cursor_value = _decode_cursor(cursor) if cursor else None
    with get_session() as session:
        model, project, _capabilities = _load_site_model(
            session,
            model_id=model_id,
            user=user,
            required_capability="ontology.data.read",
        )
        query = (
            select(SpatialCoverageEvidence)
            .where(col(SpatialCoverageEvidence.site_model_id) == model.id)
            .where(col(SpatialCoverageEvidence.project_id) == project.id)
            .where(col(SpatialCoverageEvidence.tenant_id) == project.tenant_id)
            .where(branch_scope_clause(SpatialCoverageEvidence))
            .where(col(SpatialCoverageEvidence.observed_at) <= observed_before)
        )
        if observed_after is not None:
            query = query.where(col(SpatialCoverageEvidence.observed_at) >= observed_after)
        if cursor_value is not None:
            cursor_time, cursor_id = cursor_value
            query = query.where(
                or_(
                    col(SpatialCoverageEvidence.observed_at) > cursor_time,
                    and_(
                        col(SpatialCoverageEvidence.observed_at) == cursor_time,
                        col(SpatialCoverageEvidence.id) > cursor_id,
                    ),
                )
            )
        rows = list(
            session.exec(
                query.order_by(
                    col(SpatialCoverageEvidence.observed_at),
                    col(SpatialCoverageEvidence.id),
                ).limit(limit + 1)
            ).all()
        )
        page = rows[:limit]
        _enforce_coverage_entity_access(
            session,
            entity_ids={
                entity_id
                for row in page
                for entity_id in (row.frame_entity_id, row.observer_entity_id)
            },
            project_id=project.id,
            tenant_id=project.tenant_id,
        )
        has_more = len(rows) > limit
        return {
            "items": [_coverage_response(row) for row in page],
            "has_more": has_more,
            "next_cursor": _encode_cursor(page[-1]) if has_more and page else None,
            "observed_after": observed_after,
            "observed_before": observed_before,
        }


@router.get("/site-models/{model_id}/coverage-projection")
def get_site_model_coverage_projection(
    model_id: uuid.UUID,
    frame_entity_id: uuid.UUID,
    observer_entity_id: uuid.UUID | None = None,
    source_operation_run_id: uuid.UUID | None = None,
    observed_after_epoch_seconds: float | None = None,
    observed_before_epoch_seconds: float | None = None,
    resolution_m: float = Query(
        default=0.1,
        ge=MIN_COVERAGE_RESOLUTION_METRES,
        le=MAX_COVERAGE_RESOLUTION_METRES,
    ),
    user: AuthUser = Depends(get_current_user),
) -> dict[str, Any]:
    """Derive content-addressed occupancy and frontiers from a complete ray window."""

    observed_after = (
        site_model_world_time(observed_after_epoch_seconds)
        if observed_after_epoch_seconds is not None
        else None
    )
    observed_before = site_model_world_time(observed_before_epoch_seconds)
    if observed_after is not None and observed_after > observed_before:
        raise HTTPException(status_code=422, detail="Coverage window begins after it ends")
    with get_session() as session:
        model, project, _capabilities = _load_site_model(
            session,
            model_id=model_id,
            user=user,
            required_capability="ontology.data.read",
        )
        # Rays stay stored under the ids that observed them; a frame or
        # observer asked for by its survivor also finds its members' rays.
        frame_ids = _stored_ids_for(session, project_id=project.id, entity_id=frame_entity_id)
        query = (
            select(SpatialCoverageEvidence)
            .where(col(SpatialCoverageEvidence.site_model_id) == model.id)
            .where(col(SpatialCoverageEvidence.project_id) == project.id)
            .where(col(SpatialCoverageEvidence.tenant_id) == project.tenant_id)
            .where(col(SpatialCoverageEvidence.frame_entity_id).in_(frame_ids))
            .where(branch_scope_clause(SpatialCoverageEvidence))
            .where(col(SpatialCoverageEvidence.observed_at) <= observed_before)
        )
        if observed_after is not None:
            query = query.where(col(SpatialCoverageEvidence.observed_at) >= observed_after)
        if observer_entity_id is not None:
            query = query.where(
                col(SpatialCoverageEvidence.observer_entity_id).in_(
                    _stored_ids_for(session, project_id=project.id, entity_id=observer_entity_id)
                )
            )
        if source_operation_run_id is not None:
            query = query.where(
                col(SpatialCoverageEvidence.source_operation_run_id) == source_operation_run_id
            )
        rows = list(
            session.exec(
                query.order_by(
                    col(SpatialCoverageEvidence.observed_at),
                    col(SpatialCoverageEvidence.id),
                ).limit(MAX_COVERAGE_PROJECTION_RAYS + 1)
            ).all()
        )
        if len(rows) > MAX_COVERAGE_PROJECTION_RAYS:
            raise HTTPException(
                status_code=413,
                detail=(
                    "Coverage projection exceeds the complete in-request ray limit; "
                    "narrow its time, frame, observer, or operation window"
                ),
            )
        cited_entity_ids = {frame_entity_id}
        cited_entity_ids.update(row.frame_entity_id for row in rows)
        cited_entity_ids.update(row.observer_entity_id for row in rows)
        if observer_entity_id is not None:
            cited_entity_ids.add(observer_entity_id)
        _enforce_coverage_entity_access(
            session,
            entity_ids=cited_entity_ids,
            project_id=project.id,
            tenant_id=project.tenant_id,
        )
        try:
            projection = project_spatial_coverage(
                [
                    CoverageRayEvidence(
                        evidence_id=row.id,
                        observer_entity_id=row.observer_entity_id,
                        source_operation_run_id=row.source_operation_run_id,
                        observed_at=row.observed_at,
                        origin_m=(row.origin_x_m, row.origin_y_m, row.origin_z_m),
                        endpoint_m=(
                            row.endpoint_x_m,
                            row.endpoint_y_m,
                            row.endpoint_z_m,
                        ),
                        terminal_kind=row.terminal_kind,  # type: ignore[arg-type]
                        confidence=row.confidence,
                        payload_hash=row.payload_hash,
                    )
                    for row in rows
                ],
                resolution_m=resolution_m,
                max_cells=MAX_COVERAGE_PROJECTION_CELLS,
            )
        except CoverageProjectionLimitExceeded as exc:
            raise HTTPException(status_code=413, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {
            **projection,
            "site_model_id": str(model.id),
            "frame_entity_id": str(frame_entity_id),
            "observer_entity_id": (
                str(observer_entity_id) if observer_entity_id is not None else None
            ),
            "source_operation_run_id": (
                str(source_operation_run_id) if source_operation_run_id is not None else None
            ),
            "observed_after": observed_after,
            "observed_before": observed_before,
        }


def _enforce_coverage_entity_access(
    session,
    *,
    entity_ids: set[uuid.UUID],
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
) -> None:
    """404 unless every cited entity is live and readable (and released, when public).

    A ray cites the ids it was stored with. One a merge took away is archived
    on Main by that merge, not deleted, so it still counts as live; its own
    read rules still apply.
    """
    if not entity_ids:
        return
    merged_away = spatial_identity_fold(
        session, project_id=project_id, entity_ids=entity_ids
    ).merged_away
    entities = list(
        session.exec(
            select(Entity)
            .where(col(Entity.id).in_(entity_ids))
            .where(col(Entity.project_id) == project_id)
            .where(col(Entity.tenant_id) == tenant_id)
            .where(or_(col(Entity.archived_at).is_(None), col(Entity.id).in_(merged_away)))
        ).all()
    )
    if len(entities) != len(entity_ids) or public_embed_hidden(
        session, project_id, AssetKind.ENTITY, entity_ids
    ):
        raise HTTPException(status_code=404, detail="Coverage evidence not found")


def _stored_ids_for(session, *, project_id: uuid.UUID, entity_id: uuid.UUID) -> set[uuid.UUID]:
    """The entity ``entity_id`` answers as now, and the members whose rays it presents."""

    target = spatial_identity_fold(session, project_id=project_id, entity_ids=[entity_id]).of(
        entity_id
    )
    return {target, *foldable_members_of(session, canonical_ids=[target]).get(target, [])}


def _coverage_response(row: SpatialCoverageEvidence) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "frame_entity_id": str(row.frame_entity_id),
        "observer_entity_id": str(row.observer_entity_id),
        "origin_m": [row.origin_x_m, row.origin_y_m, row.origin_z_m],
        "endpoint_m": [row.endpoint_x_m, row.endpoint_y_m, row.endpoint_z_m],
        "terminal_kind": row.terminal_kind,
        "observed_at": row.observed_at,
        "confidence": row.confidence,
        "source_operation_run_id": str(row.source_operation_run_id),
        "source_locator": row.source_locator,
        "claim_fingerprint": row.claim_fingerprint,
        "payload_hash": row.payload_hash,
    }


def _encode_cursor(row: SpatialCoverageEvidence) -> str:
    raw = f"{row.observed_at.astimezone(timezone.utc).isoformat()}|{row.id}"
    return base64.urlsafe_b64encode(raw.encode("utf-8")).decode("ascii").rstrip("=")


def _decode_cursor(value: str) -> tuple[datetime, uuid.UUID]:
    try:
        padded = value + "=" * (-len(value) % 4)
        raw = base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8")
        observed_at_raw, identifier_raw = raw.split("|", 1)
        observed_at = datetime.fromisoformat(observed_at_raw)
        if observed_at.tzinfo is None or observed_at.utcoffset() is None:
            raise ValueError("cursor time is naive")
        return observed_at.astimezone(timezone.utc), uuid.UUID(identifier_raw)
    except (UnicodeError, ValueError) as exc:
        raise HTTPException(status_code=422, detail="Coverage cursor is invalid") from exc


__all__ = ["router"]
