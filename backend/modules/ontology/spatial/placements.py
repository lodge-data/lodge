"""Project governed ontology entities into local spatial frame graphs."""

from __future__ import annotations

import hashlib
import json
import math
import uuid
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Any

from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, col, or_, select

from backend.core.ontology.branch_scope import current_project_branch_id
from backend.core.ontology.branch_visibility import is_main_owned, owned_by_clause, owner_of
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.site_models import SiteModelVersion, SpatialFrameTransform
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.ontology.entity_survivors import foldable_members_of
from backend.modules.ontology.projection.contract import (
    REVIEW_STATUS_ACCEPTED,
    REVIEW_STATUS_PROPOSED,
    REVIEW_STATUS_SUPERSEDED,
    ProjectionEnvelope,
    complete_projection_run,
    start_projection_run,
)
from backend.modules.ontology.spatial.frame_graph import (
    SpatialFrameGraphError,
    euler_degrees_to_quaternion,
    latest_frame_transforms,
    normalize_quaternion,
    resolve_frame_poses,
)
from backend.modules.ontology.spatial.geometry import ensure_default_box_geometry
from backend.modules.ontology.spatial.merged_identities import (
    fold_entity,
    present_frame_claims,
    present_site_models,
    spatial_identity_fold,
)
from backend.modules.ontology.spatial.source_claims import (
    supersede_competing_source_claims,
    validate_source_assignments,
)
from backend.modules.ontology.spatial.uncertainty import normalize_transform_uncertainty

MAX_LOCAL_COORDINATE_METRES = 1_000_000.0


@dataclass(frozen=True)
class SpatialObservation:
    entity_id: uuid.UUID
    frame_entity_id: uuid.UUID
    x_m: float
    y_m: float
    z_m: float
    observed_at: datetime | None
    confidence: float | None = None
    orientation_quaternion: tuple[float, float, float, float] | None = None
    dimensions_m: tuple[float, float, float] | None = None
    source_locator: dict[str, Any] | None = None
    uncertainty: dict[str, Any] | None = None


def _claim_fingerprint(
    envelope: ProjectionEnvelope,
    *,
    child_entity_id: uuid.UUID,
    observed_at: datetime,
) -> str:
    """Identify one observed source claim without conflating event time."""

    source_identity = {
        "asset_kind": envelope.source.asset_kind.value,
        "asset_id": str(envelope.source.asset_id),
        "materialization_id": (
            str(envelope.source.materialization_id)
            if envelope.source.materialization_id is not None
            else None
        ),
        "locator": envelope.source.locator,
        "projection_run_id": str(envelope.run_id) if envelope.source.locator is None else None,
        "child_entity_id": str(child_entity_id),
        "observed_at": observed_at.isoformat(),
    }
    canonical = json.dumps(source_identity, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _normalized_observed_at(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("spatial observation time must include a timezone")
    return value.astimezone(timezone.utc)


def _assert_observed_claim_unchanged(
    existing: SpatialFrameTransform,
    candidate: SpatialFrameTransform,
) -> None:
    """Reject a replay that reuses source identity for different evidence."""

    fields = (
        "parent_entity_id",
        "observed_at",
        "x_m",
        "y_m",
        "z_m",
        "qx",
        "qy",
        "qz",
        "qw",
        "confidence",
        "uncertainty",
    )
    if any(getattr(existing, field) != getattr(candidate, field) for field in fields):
        raise ValueError("a spatial source claim cannot be rewritten with different values")


def _validate_transform_scope(
    *,
    model: SiteModelVersion,
    root_entity_id: uuid.UUID,
    child: Entity,
    parent: Entity,
    envelope: ProjectionEnvelope,
) -> None:
    if model.status != "ready":
        raise ValueError("spatial transforms require a validated site model")
    if {
        model.project_id,
        child.project_id,
        parent.project_id,
        envelope.project_id,
    } != {model.project_id}:
        raise ValueError("spatial transform frames and model must share a project")
    if {
        model.tenant_id,
        child.tenant_id,
        parent.tenant_id,
        envelope.tenant_id,
    } != {model.tenant_id}:
        raise ValueError("spatial transform frames and model must share a tenant")
    if {
        model.project_branch_id,
        owner_of(child),
        envelope.project_branch_id,
    } != {model.project_branch_id}:
        raise ValueError("spatial transform frames and model must share a branch")
    parent_is_inherited_root = (
        not is_main_owned(model) and is_main_owned(parent) and parent.id == root_entity_id
    )
    if owner_of(parent) != model.project_branch_id and not parent_is_inherited_root:
        raise ValueError("spatial transform frames and model must share a branch")


def set_frame_transform(
    session: Session,
    *,
    model: SiteModelVersion,
    child: Entity,
    parent: Entity,
    position_m: tuple[float, float, float],
    observed_at: datetime | None,
    projection_envelope: ProjectionEnvelope,
    orientation_quaternion: tuple[float, float, float, float] | None = None,
    orientation_degrees: tuple[float, float, float] | None = None,
    uncertainty: dict[str, Any] | None = None,
) -> SpatialFrameTransform:
    """Idempotently write one child-to-parent transform and reject cycles.

    The transform is written for the entities that answer for ``child`` and
    ``parent`` now, so a frame given as a merged member lands on its survivor.
    """

    child = fold_entity(session, child)
    parent = fold_entity(session, parent)
    identity_fold = spatial_identity_fold(
        session,
        project_id=model.project_id,
        entity_ids={model.facility_entity_id, child.id, parent.id},
    )
    root_entity_id = identity_fold.of(model.facility_entity_id)
    _validate_transform_scope(
        model=model,
        root_entity_id=root_entity_id,
        child=child,
        parent=parent,
        envelope=projection_envelope,
    )
    observed_at = _normalized_observed_at(observed_at)
    if child.id == root_entity_id:
        raise ValueError("the site-model facility is the root spatial frame")
    if child.id == parent.id:
        raise ValueError("a spatial frame cannot be its own parent")
    coordinates = tuple(float(value) for value in position_m)
    if not all(
        math.isfinite(value) and abs(value) <= MAX_LOCAL_COORDINATE_METRES for value in coordinates
    ):
        raise ValueError("spatial transform coordinates must be finite local metre values")
    if orientation_quaternion is not None and orientation_degrees is not None:
        raise ValueError("provide either quaternion or Euler orientation, not both")
    quaternion = (
        normalize_quaternion(orientation_quaternion)
        if orientation_quaternion is not None
        else euler_degrees_to_quaternion(orientation_degrees or (0.0, 0.0, 0.0))
    )
    confidence = projection_envelope.confidence
    if confidence is not None and (not math.isfinite(confidence) or not 0 <= confidence <= 1):
        raise ValueError("spatial transform confidence must be between zero and one")
    uncertainty = normalize_transform_uncertainty(uncertainty)
    claim_fingerprint = (
        _claim_fingerprint(
            projection_envelope,
            child_entity_id=child.id,
            observed_at=observed_at,
        )
        if observed_at is not None
        else None
    )
    row_query = (
        select(SpatialFrameTransform)
        .where(col(SpatialFrameTransform.site_model_id) == model.id)
        .where(col(SpatialFrameTransform.child_entity_id) == child.id)
        .where(owned_by_clause(SpatialFrameTransform, projection_envelope.project_branch_id))
    )
    if observed_at is None:
        row_query = row_query.where(col(SpatialFrameTransform.observed_at).is_(None))
    else:
        row_query = row_query.where(
            col(SpatialFrameTransform.claim_fingerprint) == claim_fingerprint
        )
    row = session.exec(row_query).first()
    candidate = SpatialFrameTransform(
        id=row.id if row is not None else uuid.uuid4(),
        tenant_id=projection_envelope.tenant_id,
        project_id=model.project_id,
        project_branch_id=projection_envelope.project_branch_id,
        site_model_id=model.id,
        child_entity_id=child.id,
        parent_entity_id=parent.id,
        x_m=coordinates[0],
        y_m=coordinates[1],
        z_m=coordinates[2],
        qx=quaternion[0],
        qy=quaternion[1],
        qz=quaternion[2],
        qw=quaternion[3],
        observed_at=observed_at,
        source_locator=projection_envelope.source.locator,
        uncertainty=uncertainty,
        claim_fingerprint=claim_fingerprint,
        projection_run_id=projection_envelope.run_id,
        projector_id=projection_envelope.projector_id,
        write_scope=projection_envelope.write_scope,
        confidence=confidence,
        review_status=projection_envelope.review_status,
    )
    if row is not None and observed_at is not None:
        _assert_observed_claim_unchanged(row, candidate)
        if (
            row.review_status == REVIEW_STATUS_SUPERSEDED
            and candidate.review_status in {REVIEW_STATUS_ACCEPTED, REVIEW_STATUS_PROPOSED}
        ):
            row.review_status = candidate.review_status
            row.projection_run_id = candidate.projection_run_id
            row.projector_id = candidate.projector_id
            row.write_scope = candidate.write_scope
            session.add(row)
            session.flush()
        return row
    check_at = observed_at or datetime.now(timezone.utc)
    stored_current = latest_frame_transforms(session, model=model, as_of=check_at)
    identity_fold = identity_fold.covering(
        session,
        (
            entity_id
            for item in stored_current
            for entity_id in (item.child_entity_id, item.parent_entity_id)
        ),
    )
    current: dict[uuid.UUID, SpatialFrameTransform] = {}
    for item in present_frame_claims(stored_current, identity_fold, window=None):
        current.setdefault(item.child_entity_id, item)
    proposed = [item for child_id, item in current.items() if child_id != child.id]
    proposed.append(candidate)
    try:
        resolve_frame_poses(proposed, root_entity_id=root_entity_id)
    except SpatialFrameGraphError as exc:
        raise ValueError(str(exc)) from exc
    if row is not None and observed_at is None and row.parent_entity_id != parent.id:
        raise ValueError("a static frame parent is immutable within a site-model version")
    target = row or candidate
    target.parent_entity_id = candidate.parent_entity_id
    target.x_m, target.y_m, target.z_m = coordinates
    target.qx, target.qy, target.qz, target.qw = quaternion
    target.source_locator = candidate.source_locator
    target.uncertainty = candidate.uncertainty
    target.claim_fingerprint = candidate.claim_fingerprint
    target.projection_run_id = projection_envelope.run_id
    target.projector_id = projection_envelope.projector_id
    target.write_scope = projection_envelope.write_scope
    target.confidence = confidence
    target.review_status = projection_envelope.review_status
    if observed_at is not None:
        try:
            with session.begin_nested():
                session.add(target)
                session.flush()
        except IntegrityError:
            winner = session.exec(row_query).first()
            if winner is None:
                raise
            _assert_observed_claim_unchanged(winner, candidate)
            return winner
    else:
        session.add(target)
        session.flush()
    return target


def place_entity(
    session: Session,
    *,
    model: SiteModelVersion,
    entity: Entity,
    x_m: float,
    y_m: float,
    z_m: float,
    observed_at: datetime | None,
    projection_envelope: ProjectionEnvelope,
    geometry_kind: str = "box",
    dimensions_m: tuple[float, float, float] | None = None,
    render_mode: str = "overlay_and_reconstruction",
    orientation_degrees: tuple[float, float, float] | None = None,
    orientation_quaternion: tuple[float, float, float, float] | None = None,
    parent_frame: Entity | None = None,
    uncertainty: dict[str, Any] | None = None,
) -> SpatialFrameTransform:
    """Project an entity geometry and transform without mutating its properties."""

    if geometry_kind != "box":
        raise ValueError("place_entity supports box geometry; bind mesh geometry separately")
    dimensions = dimensions_m or (0.25, 0.25, 0.25)
    ensure_default_box_geometry(
        session,
        model=model,
        entity=entity,
        dimensions_m=dimensions,
        projection_envelope=projection_envelope,
        render_mode=render_mode,
    )
    parent = parent_frame or session.get(Entity, model.facility_entity_id)
    if parent is None:
        raise ValueError("site-model root entity not found")
    return set_frame_transform(
        session,
        model=model,
        child=entity,
        parent=parent,
        position_m=(x_m, y_m, z_m),
        observed_at=observed_at,
        projection_envelope=projection_envelope,
        orientation_degrees=orientation_degrees,
        orientation_quaternion=orientation_quaternion,
        uncertainty=uncertainty,
    )


def _models_for_frames(
    session: Session,
    *,
    project_id: uuid.UUID,
    frame_ids: set[uuid.UUID],
    site_model_id: uuid.UUID | None = None,
) -> dict[uuid.UUID, SiteModelVersion]:
    query = (
        select(SiteModelVersion)
        .where(col(SiteModelVersion.project_id) == project_id)
        .where(col(SiteModelVersion.status) == "ready")
        .where(owned_by_clause(SiteModelVersion, current_project_branch_id()))
        .order_by(col(SiteModelVersion.activated_at).desc().nullslast())
        .order_by(col(SiteModelVersion.version).desc())
    )
    if site_model_id is not None:
        query = query.where(col(SiteModelVersion.id) == site_model_id)
    # A model whose facility was merged away answers for the survivor, with
    # the version it presents there breaking activation-time ties.
    candidates = list(session.exec(query).all())
    presented = present_site_models(session, project_id=project_id, models=candidates)
    models = sorted(
        candidates,
        key=lambda model: (
            model.activated_at is None,
            -model.activated_at.timestamp() if model.activated_at is not None else 0.0,
            -presented[model.id].version,
        ),
    )
    selected: dict[uuid.UUID, SiteModelVersion] = {}
    for model in models:
        selected.setdefault(presented[model.id].facility_entity_id, model)
    unresolved = frame_ids - selected.keys()
    if unresolved:
        model_ids = [model.id for model in models]
        if not model_ids:
            return selected
        survivor_of = {frame_id: frame_id for frame_id in unresolved}
        for survivor, members in foldable_members_of(session, canonical_ids=unresolved).items():
            survivor_of.update(dict.fromkeys(members, survivor))
        transforms = session.exec(
            select(SpatialFrameTransform)
            .where(col(SpatialFrameTransform.child_entity_id).in_(survivor_of.keys()))
            .where(col(SpatialFrameTransform.project_id) == project_id)
            .where(col(SpatialFrameTransform.site_model_id).in_(model_ids))
        ).all()
        models_by_id = {model.id: model for model in models}
        model_rank = {model.id: index for index, model in enumerate(models)}
        for transform in sorted(
            transforms,
            key=lambda item: (
                model_rank[item.site_model_id],
                str(survivor_of[item.child_entity_id]),
            ),
        ):
            resolved_model = models_by_id.get(transform.site_model_id)
            if resolved_model is not None:
                selected.setdefault(survivor_of[transform.child_entity_id], resolved_model)
    return selected


def project_spatial_observations(
    session: Session,
    *,
    project_id: uuid.UUID,
    source_asset_id: uuid.UUID,
    observations: list[SpatialObservation],
    actor_id: uuid.UUID | None = None,
    projector_id: str = "spatial_observation_feed",
    source_asset_kind: AssetKind = AssetKind.DATATABLE,
    trigger_kind: str = "spatial_observation_feed",
    site_model_id: uuid.UUID | None = None,
    projection_metadata: dict[str, Any] | None = None,
) -> int:
    """Project calibrated observations relative to room, sensor, or robot frames."""

    if not observations:
        return 0
    project = session.get(Project, project_id)
    if project is None:
        raise ValueError(f"project {project_id} not found")
    # Observations name entities as their source saw them. Each lands on the
    # entity that answers for it now; a merged-away member that may not fold
    # keeps its own observations even though its Main row is archived.
    identity_fold = spatial_identity_fold(
        session,
        project_id=project_id,
        entity_ids={
            identifier
            for observation in observations
            for identifier in (observation.entity_id, observation.frame_entity_id)
        },
    )
    observations = [
        replace(
            observation,
            entity_id=identity_fold.of(observation.entity_id),
            frame_entity_id=identity_fold.of(observation.frame_entity_id),
        )
        for observation in observations
    ]
    entity_ids = {
        identifier
        for observation in observations
        for identifier in (observation.entity_id, observation.frame_entity_id)
    }
    entities = {
        entity.id: entity
        for entity in session.exec(
            select(Entity)
            .where(col(Entity.project_id) == project_id)
            .where(col(Entity.id).in_(entity_ids))
            .where(
                or_(
                    col(Entity.archived_at).is_(None),
                    col(Entity.id).in_(identity_fold.merged_away),
                )
            )
        ).all()
    }
    models = _models_for_frames(
        session,
        project_id=project_id,
        frame_ids={row.frame_entity_id for row in observations},
        site_model_id=site_model_id,
    )
    resolved = [
        (
            row,
            models.get(row.frame_entity_id),
            entities.get(row.entity_id),
            entities.get(row.frame_entity_id),
        )
        for row in observations
    ]
    resolved = [item for item in resolved if all(item[1:])]
    if not resolved:
        return 0

    validate_source_assignments(
        [
            (row.source_locator, row.observed_at, row.entity_id)
            for row, *_rest in resolved
        ]
    )

    run, envelope = start_projection_run(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=source_asset_kind,
        source_asset_id=source_asset_id,
        trigger_kind=trigger_kind,
        projector_id=projector_id,
        write_scope=f"{projector_id}:{source_asset_id}",
        actor_id=actor_id,
        confidence=min(
            (row.confidence for row, *_rest in resolved if row.confidence is not None),
            default=None,
        ),
        metadata=dict(projection_metadata or {}),
    )
    for observation, model, entity, frame in resolved:
        if model is None or entity is None or frame is None:
            raise ValueError("a resolved spatial observation lost its visible model or entity")
        supersede_competing_source_claims(
            session,
            model=model,
            entity_id=entity.id,
            source_locator=observation.source_locator,
            observed_at=observation.observed_at,
            write_scope=envelope.write_scope,
        )
        place_entity(
            session,
            model=model,
            entity=entity,
            parent_frame=frame,
            x_m=observation.x_m,
            y_m=observation.y_m,
            z_m=observation.z_m,
            observed_at=observation.observed_at,
            projection_envelope=replace(
                envelope,
                source=replace(envelope.source, locator=observation.source_locator),
                confidence=observation.confidence,
            ),
            orientation_quaternion=observation.orientation_quaternion,
            dimensions_m=observation.dimensions_m,
            uncertainty=observation.uncertainty,
        )
    complete_projection_run(
        session,
        run,
        metadata={**dict(projection_metadata or {}), "transforms": len(resolved)},
    )
    return len(resolved)


__all__ = [
    "SpatialObservation",
    "place_entity",
    "project_spatial_observations",
    "set_frame_transform",
]
