"""Capture immutable, simulation-ready state from an ontology spatial world."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from sqlmodel import Session, col, or_, select

from backend.core.ontology.branch_scope import (
    branch_scope_clause,
    current_project_branch_id,
)
from backend.core.ontology.branch_visibility import owned_by_clause
from backend.models.access.users import User
from backend.models.file_asset import FileAsset
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operations import (
    OntologyObjectState,
    OntologyObjectStateTransition,
    OntologyOperationRun,
)
from backend.models.knowledge.site_models import (
    SiteModelEntityGeometry,
    SiteModelVersion,
    SpatialFrameTransform,
    SpatialWorldSnapshot,
)
from backend.modules.ontology.spatial import beliefs, constraints
from backend.modules.ontology.spatial.frame_graph import ResolvedFramePose, resolve_frame_poses
from backend.modules.ontology.spatial.merged_identities import (
    PresentedSiteModel,
    present_geometries,
    present_site_models,
    site_model_identity_fold,
)
from backend.modules.ontology.spatial.relationships import active_spatial_relationships
from backend.modules.ontology.spatial.snapshot_embedded_frames import (
    embedded_visual_frame_payload,
    embedded_visual_frames,
)
from backend.modules.ontology.spatial.snapshot_geometry_payload import geometry_payload
from backend.modules.ontology.spatial.snapshot_integrity import (
    spatial_world_snapshot_hash,
    verify_spatial_world_snapshot,
)
from backend.modules.ontology.spatial.snapshot_payload import relationship_payload
from backend.modules.ontology.spatial.uncertainty import serialize_uncertainty

SPATIAL_WORLD_SNAPSHOT_SCHEMA_VERSION = 9


def capture_spatial_world_snapshot(
    session: Session,
    *,
    model: SiteModelVersion,
    captured_by: uuid.UUID | None = None,
    source_operation_run_id: uuid.UUID | None = None,
    label: str | None = None,
) -> SpatialWorldSnapshot:
    """Freeze the complete resolved site-model world visible at capture time.

    The world is presented on the entities that answer for it now: rows
    stored under merged members appear on their survivors, and the stored
    rows themselves are left exactly as written.
    """

    captured = datetime.now(timezone.utc)
    if model.status != "ready":
        raise ValueError("spatial world snapshots require a ready site model")
    if model.project_branch_id != current_project_branch_id():
        raise ValueError("site model is outside the selected project branch")
    _validate_captured_by(session, model=model, captured_by=captured_by)
    source_file = session.get(FileAsset, model.source_file_id)
    if (
        source_file is None
        or source_file.project_id != model.project_id
        or source_file.tenant_id != model.tenant_id
        or source_file.project_branch_id != model.project_branch_id
        or source_file.deleted_at is not None
        or not source_file.blob_key
        or not _is_sha256(source_file.content_hash)
    ):
        raise ValueError("site-model source file is unavailable or unhashed")
    _validate_source_operation(
        session,
        model=model,
        source_operation_run_id=source_operation_run_id,
    )

    stored_geometries = list(
        session.exec(
            select(SiteModelEntityGeometry)
            .where(col(SiteModelEntityGeometry.site_model_id) == model.id)
            .where(col(SiteModelEntityGeometry.tenant_id) == model.tenant_id)
            .where(col(SiteModelEntityGeometry.project_id) == model.project_id)
            .where(owned_by_clause(SiteModelEntityGeometry, model.project_branch_id))
            .order_by(col(SiteModelEntityGeometry.entity_id))
        ).all()
    )
    identity_fold = site_model_identity_fold(session, model=model, geometries=stored_geometries)
    geometries = present_geometries(stored_geometries, identity_fold)
    belief_result = beliefs.current_frame_beliefs(
        session,
        model=model,
        as_of=captured,
        geometry_dimensions=beliefs.box_geometry_dimensions(geometries),
        identity_fold=identity_fold,
    )
    root_entity_id = belief_result.root_entity_id
    transforms = belief_result.transforms
    resolved = resolve_frame_poses(transforms, root_entity_id=root_entity_id)
    missing_poses = {
        geometry.entity_id
        for geometry in geometries
        if geometry.entity_id != root_entity_id and geometry.entity_id not in resolved
    }
    if missing_poses:
        raise ValueError(
            "entity geometry is disconnected from the site-model root: "
            + ", ".join(sorted(str(value) for value in missing_poses))
        )

    frame_ids = {root_entity_id}
    embedded_visuals = embedded_visual_frames(geometries=geometries, resolved=resolved)
    for geometry in geometries:
        frame_ids.add(geometry.entity_id)
        pose = resolved.get(geometry.entity_id)
        if pose is not None:
            frame_ids.update(pose.frame_path)
    frame_ids.update(embedded_visuals)
    entities = _load_entities(
        session,
        model=model,
        entity_ids=frame_ids,
        merged_away=belief_result.identity_fold.merged_away,
    )
    states = _states_at_capture(
        session,
        model=model,
        entity_ids=frame_ids,
        captured_at=captured,
    )
    relationships = active_spatial_relationships(
        session,
        model=model,
        entity_ids=frame_ids,
        at=captured,
    )
    constraint_audits = constraints.evaluate_spatial_constraints(
        relationships=relationships,
        geometries=geometries,
        resolved_poses=resolved,
    )
    candidate_constraint_audits = constraints.evaluate_candidate_constraints(
        relationships=relationships,
        geometries=geometries,
        selected_transforms=transforms,
        candidate_transforms_by_id=belief_result.candidate_transforms_by_id,
        belief_audits=belief_result.audit_by_entity,
        root_entity_id=root_entity_id,
    )
    geometry_by_entity = {row.entity_id: row for row in geometries}
    transform_by_child = {row.child_entity_id: row for row in transforms}
    normalized_label = label.strip() if label and label.strip() else None
    entity_payloads = [
        _entity_payload(
            entity=entities[entity_id],
            state=states.get(entity_id),
            geometry=geometry_by_entity.get(entity_id),
            resolved_pose=resolved.get(entity_id),
            transform=transform_by_child.get(entity_id),
            belief=constraints.attach_candidate_constraints(
                belief_result.audit_by_entity.get(entity_id),
                candidate_constraint_audits.get(entity_id, {}),
            ),
            constraint_audits=constraint_audits.get(entity_id, []),
            is_root=entity_id == root_entity_id,
            embedded_visual=embedded_visuals.get(entity_id),
        )
        for entity_id in sorted(frame_ids, key=str)
    ]
    relationship_payloads = [relationship_payload(row) for row in relationships]
    payload = {
        "schema_version": SPATIAL_WORLD_SNAPSHOT_SCHEMA_VERSION,
        "captured_at": captured.isoformat(),
        "captured_by": str(captured_by) if captured_by is not None else None,
        "label": normalized_label,
        "source_operation_run_id": (
            str(source_operation_run_id) if source_operation_run_id is not None else None
        ),
        "project_id": str(model.project_id),
        "tenant_id": str(model.tenant_id) if model.tenant_id is not None else None,
        "project_branch_id": (
            str(model.project_branch_id) if model.project_branch_id is not None else None
        ),
        "site_model": _site_model_payload(
            model,
            source_file,
            presented=present_site_models(session, project_id=model.project_id, models=[model])[
                model.id
            ],
        ),
        "entities": entity_payloads,
        "relationships": relationship_payloads,
    }
    content_hash = spatial_world_snapshot_hash(payload)
    snapshot = SpatialWorldSnapshot(
        tenant_id=model.tenant_id,
        project_id=model.project_id,
        project_branch_id=model.project_branch_id,
        site_model_id=model.id,
        captured_at=captured,
        captured_by=captured_by,
        source_operation_run_id=source_operation_run_id,
        label=normalized_label,
        schema_version=SPATIAL_WORLD_SNAPSHOT_SCHEMA_VERSION,
        content_hash=content_hash,
        entity_count=len(entity_payloads),
        relationship_count=len(relationship_payloads),
        snapshot=payload,
    )
    session.add(snapshot)
    session.flush()
    return snapshot


def _validate_source_operation(
    session: Session,
    *,
    model: SiteModelVersion,
    source_operation_run_id: uuid.UUID | None,
) -> None:
    if source_operation_run_id is None:
        return
    run = session.get(OntologyOperationRun, source_operation_run_id)
    if (
        run is None
        or run.project_id != model.project_id
        or run.tenant_id != model.tenant_id
        or run.project_branch_id != model.project_branch_id
    ):
        raise ValueError("source operation run is outside the site-model scope")


def _validate_captured_by(
    session: Session,
    *,
    model: SiteModelVersion,
    captured_by: uuid.UUID | None,
) -> None:
    if captured_by is None:
        return
    user = session.get(User, captured_by)
    if user is None or user.tenant_id not in (None, model.tenant_id):
        raise ValueError("snapshot capture actor is outside the site-model tenant")


def _load_entities(
    session: Session,
    *,
    model: SiteModelVersion,
    entity_ids: set[uuid.UUID],
    merged_away: frozenset[uuid.UUID],
) -> dict[uuid.UUID, Entity]:
    # A merged-away member is archived on Main by its merge. It is in the
    # world as itself only when it may not fold onto its survivor.
    rows = list(
        session.exec(
            select(Entity)
            .where(col(Entity.id).in_(entity_ids))
            .where(col(Entity.project_id) == model.project_id)
            .where(col(Entity.tenant_id) == model.tenant_id)
            .where(branch_scope_clause(Entity))
            .where(or_(col(Entity.archived_at).is_(None), col(Entity.id).in_(merged_away)))
        ).all()
    )
    entities = {row.id: row for row in rows}
    missing = entity_ids - entities.keys()
    if missing:
        raise ValueError(
            "spatial frame entity is unavailable in the site-model scope: "
            + ", ".join(sorted(str(value) for value in missing))
        )
    return entities


def _states_at_capture(
    session: Session,
    *,
    model: SiteModelVersion,
    entity_ids: set[uuid.UUID],
    captured_at: datetime,
) -> dict[uuid.UUID, dict[str, Any]]:
    branch_clause = _branch_clause(OntologyObjectStateTransition, model.project_branch_id)
    transitions = list(
        session.exec(
            select(OntologyObjectStateTransition)
            .where(col(OntologyObjectStateTransition.entity_id).in_(entity_ids))
            .where(col(OntologyObjectStateTransition.tenant_id) == model.tenant_id)
            .where(col(OntologyObjectStateTransition.project_id) == model.project_id)
            .where(branch_clause)
            .where(col(OntologyObjectStateTransition.entered_at) <= captured_at)
            .distinct(col(OntologyObjectStateTransition.entity_id))
            .order_by(col(OntologyObjectStateTransition.entity_id))
            .order_by(col(OntologyObjectStateTransition.entered_at).desc())
            .order_by(col(OntologyObjectStateTransition.id).desc())
        ).all()
    )
    current_states = {
        row.entity_id: row
        for row in session.exec(
            select(OntologyObjectState)
            .where(col(OntologyObjectState.entity_id).in_(entity_ids))
            .where(col(OntologyObjectState.tenant_id) == model.tenant_id)
            .where(col(OntologyObjectState.project_id) == model.project_id)
            .where(_branch_clause(OntologyObjectState, model.project_branch_id))
        ).all()
    }
    result: dict[uuid.UUID, dict[str, Any]] = {}
    for transition in transitions:
        current = current_states.get(transition.entity_id)
        context_is_current = bool(
            current is not None
            and current.state == transition.to_state
            and _aware(current.state_entered_at) == _aware(transition.entered_at)
        )
        state_context = (
            dict(current.state_context or {})
            if context_is_current and current is not None
            else None
        )
        result[transition.entity_id] = {
            "transition_id": str(transition.id),
            "state": transition.to_state,
            "previous_state": transition.from_state,
            "entered_at": _aware(transition.entered_at).isoformat(),
            "state_context": state_context,
            "state_context_current": context_is_current,
            "actor_kind": transition.actor_kind,
            "actor_id": str(transition.actor_id) if transition.actor_id else None,
            "operation_run_id": (
                str(transition.operation_run_id) if transition.operation_run_id else None
            ),
        }
    return result


def _branch_clause(model_type, branch_id: uuid.UUID | None):
    column = col(model_type.project_branch_id)
    return column.is_(None) if branch_id is None else column == branch_id


def _site_model_payload(
    model: SiteModelVersion, source_file: FileAsset, *, presented: PresentedSiteModel
) -> dict[str, Any]:
    return {
        "id": str(model.id),
        "facility_entity_id": str(presented.facility_entity_id),
        "name": model.name,
        "version": presented.version,
        "observed_at": _aware(model.observed_at).isoformat(),
        "source_format": model.source_format,
        "manifest": dict(model.manifest or {}),
        "source_file": {
            "id": str(source_file.id),
            "content_hash": source_file.content_hash,
            "content_type": source_file.content_type,
            "size_bytes": source_file.size_bytes,
        },
    }


def _entity_payload(
    *,
    entity: Entity,
    state: dict[str, Any] | None,
    geometry: SiteModelEntityGeometry | None,
    resolved_pose: ResolvedFramePose | None,
    transform: SpatialFrameTransform | None,
    belief: dict[str, Any] | None,
    constraint_audits: list[dict[str, Any]],
    is_root: bool,
    embedded_visual: dict[str, Any] | None,
) -> dict[str, Any]:
    return {
        "id": str(entity.id),
        "entity_type": entity.entity_type,
        "canonical_name": entity.canonical_name,
        "aliases": list(entity.aliases or []),
        "properties": dict(entity.properties or {}),
        "context_summary": entity.context_summary,
        "confidence": entity.confidence,
        "review_status": entity.review_status,
        "projection_run_id": str(entity.projection_run_id) if entity.projection_run_id else None,
        "source_asset_kind": entity.source_asset_kind,
        "source_asset_id": str(entity.source_asset_id) if entity.source_asset_id else None,
        "source_mapping_id": str(entity.source_mapping_id) if entity.source_mapping_id else None,
        "source_materialization_id": (
            str(entity.source_materialization_id) if entity.source_materialization_id else None
        ),
        "source_identity_key": entity.source_identity_key,
        "source_locator": entity.source_locator,
        "output_locator": entity.output_locator,
        "projector_id": entity.projector_id,
        "write_scope": entity.write_scope,
        "state": state,
        "geometry": geometry_payload(geometry, is_root=is_root),
        "frame": _frame_payload(
            resolved_pose=resolved_pose,
            transform=transform,
            belief=belief,
            constraint_audits=constraint_audits,
            is_root=is_root,
            entity_id=entity.id,
            embedded_visual=embedded_visual,
        ),
    }


def _frame_payload(
    *,
    resolved_pose: ResolvedFramePose | None,
    transform: SpatialFrameTransform | None,
    belief: dict[str, Any] | None,
    constraint_audits: list[dict[str, Any]],
    is_root: bool,
    entity_id: uuid.UUID,
    embedded_visual: dict[str, Any] | None,
) -> dict[str, Any]:
    if embedded_visual is not None:
        return embedded_visual_frame_payload(
            embedded_visual,
            constraint_audits=constraint_audits,
        )
    if is_root:
        return {
            "root": True,
            "position_m": [0.0, 0.0, 0.0],
            "orientation_quaternion": [0.0, 0.0, 0.0, 1.0],
            "frame_path_entity_ids": [str(entity_id)],
            "constraints": constraint_audits,
        }
    if resolved_pose is None or transform is None:
        raise ValueError(f"spatial frame {entity_id} has no resolved transform")
    payload = {
        "root": False,
        "transform_id": str(transform.id),
        "parent_entity_id": str(transform.parent_entity_id),
        "local_position_m": [transform.x_m, transform.y_m, transform.z_m],
        "local_orientation_quaternion": [
            transform.qx,
            transform.qy,
            transform.qz,
            transform.qw,
        ],
        "position_m": list(resolved_pose.pose.position),
        "orientation_quaternion": list(resolved_pose.pose.quaternion),
        "frame_path_entity_ids": [str(value) for value in resolved_pose.frame_path],
        "observed_at": (
            _aware(transform.observed_at).isoformat() if transform.observed_at else None
        ),
        "source_locator": transform.source_locator,
        "claim_fingerprint": transform.claim_fingerprint,
        "projection_run_id": str(transform.projection_run_id),
        "projector_id": transform.projector_id,
        "write_scope": transform.write_scope,
        "confidence": resolved_pose.confidence,
        "review_status": transform.review_status,
        "uncertainty": serialize_uncertainty(
            resolved_pose.uncertainty,
            missing_transform_ids=resolved_pose.missing_uncertainty_transform_ids,
            incompatible=resolved_pose.incompatible_uncertainty_distributions,
        ),
    }
    if belief is not None:
        payload["belief"] = belief
    payload["constraints"] = constraint_audits
    return payload


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


def _is_sha256(value: str | None) -> bool:
    return bool(
        value and len(value) == 64 and all(character in "0123456789abcdef" for character in value)
    )


__all__ = [
    "SPATIAL_WORLD_SNAPSHOT_SCHEMA_VERSION",
    "capture_spatial_world_snapshot",
    "spatial_world_snapshot_hash",
    "verify_spatial_world_snapshot",
]
