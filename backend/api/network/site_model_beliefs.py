"""Selected-entity spatial belief inspection on the normal ontology read model."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException
from sqlmodel import Session

from backend.api.auth import get_current_user
from backend.api.deps import get_session
from backend.api.network.site_model_access import (
    _load_site_model,
    _visible_site_model_entity,
)
from backend.api.network.site_model_time import site_model_world_time
from backend.core.auth.base import AuthUser
from backend.core.spatial.site_model_scope import site_model_child_query
from backend.models.knowledge.site_models import (
    SiteModelEntityGeometry,
    SpatialFrameTransform,
)
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.spatial import beliefs, constraints
from backend.modules.ontology.spatial.frame_graph import (
    SpatialFrameGraphError,
    resolve_frame_poses,
)
from backend.modules.ontology.spatial.merged_identities import (
    present_geometries,
    site_model_identity_fold,
)
from backend.modules.ontology.spatial.relationships import active_spatial_relationships
from backend.modules.permissions.data_access.record_admission import hidden_ids

router = APIRouter()


@router.get("/site-models/{model_id}/entities/{entity_id}/spatial-belief")
def get_site_model_entity_spatial_belief(
    model_id: uuid.UUID,
    entity_id: uuid.UUID,
    as_of_epoch_seconds: float | None = None,
    user: AuthUser = Depends(get_current_user),
) -> dict:
    """Return the complete derived belief and candidate audits for one visible entity."""

    at = site_model_world_time(as_of_epoch_seconds)
    with get_session() as session:
        model, project, _capabilities = _load_site_model(
            session,
            model_id=model_id,
            user=user,
            required_capability="ontology.data.read",
        )
        # A merged-away id answers as the entity it folds onto, which is the
        # id the presented beliefs are keyed by.
        entity_id = _visible_site_model_entity(
            session,
            project=project,
            entity_id=entity_id,
        ).id
        stored_geometries = list(
            session.exec(site_model_child_query(SiteModelEntityGeometry, model=model)).all()
        )
        try:
            identity_fold = site_model_identity_fold(
                session, model=model, geometries=stored_geometries
            )
            geometries = present_geometries(stored_geometries, identity_fold)
            result = beliefs.current_frame_beliefs(
                session,
                model=model,
                as_of=at,
                geometry_dimensions=beliefs.box_geometry_dimensions(geometries),
                identity_fold=identity_fold,
            )
            root_entity_id = result.root_entity_id
            resolved = resolve_frame_poses(
                result.transforms,
                root_entity_id=root_entity_id,
            )
            frame_ids = {root_entity_id}
            for geometry in geometries:
                frame_ids.add(geometry.entity_id)
                pose = resolved.get(geometry.entity_id)
                if pose is None:
                    raise SpatialFrameGraphError(
                        f"entity {geometry.entity_id} is disconnected from the facility frame"
                    )
                frame_ids.update(pose.frame_path)
            relationships = active_spatial_relationships(
                session,
                model=model,
                entity_ids=frame_ids,
                at=at,
            )
            selected_relationships = [
                relationship
                for relationship in relationships
                if relationship.from_entity_id == entity_id
            ]
            selected_constraints = constraints.evaluate_spatial_constraints(
                relationships=selected_relationships,
                geometries=geometries,
                resolved_poses=resolved,
            ).get(entity_id, [])
            entity_audit = result.audit_by_entity.get(entity_id)
            candidate_audits = constraints.evaluate_candidate_constraints(
                relationships=selected_relationships,
                geometries=geometries,
                selected_transforms=result.transforms,
                candidate_transforms_by_id=result.candidate_transforms_by_id,
                belief_audits={entity_id: entity_audit} if entity_audit is not None else {},
                root_entity_id=root_entity_id,
            )
        except (SpatialFrameGraphError, ValueError) as exc:
            raise HTTPException(
                status_code=409,
                detail="Spatial belief could not be resolved",
            ) from exc

        audit = constraints.attach_candidate_constraints(
            entity_audit,
            candidate_audits.get(entity_id, {}),
        )
        try:
            frame_path_ids = _candidate_frame_path_ids(
                entity_id=entity_id,
                root_entity_id=root_entity_id,
                selected_transforms=result.transforms,
                candidate_transforms_by_id=result.candidate_transforms_by_id,
                audit=audit,
            )
        except (SpatialFrameGraphError, ValueError) as exc:
            raise HTTPException(
                status_code=409,
                detail="Spatial belief could not be resolved",
            ) from exc
        try:
            _enforce_evidence_visibility(
                session,
                project_id=project.id,
                audit=audit,
                selected_constraints=selected_constraints,
                frame_path_ids=frame_path_ids,
            )
        except ValueError as exc:
            raise HTTPException(
                status_code=409,
                detail="Spatial belief evidence is malformed",
            ) from exc
        selected = next(
            (row for row in result.transforms if row.child_entity_id == entity_id),
            None,
        )
        return {
            "as_of": at,
            "entity_id": str(entity_id),
            "selected_transform_id": str(selected.id) if selected is not None else None,
            "selected_constraints": selected_constraints,
            "belief": audit,
        }


def _enforce_evidence_visibility(
    session: Session,
    *,
    project_id: uuid.UUID,
    audit: dict | None,
    selected_constraints: list[dict],
    frame_path_ids: set[uuid.UUID],
) -> None:
    """404 unless the caller may read every entity and relationship the belief cites."""
    referenced_ids = set(frame_path_ids)
    relationship_ids: set[uuid.UUID] = set()
    for constraint in selected_constraints:
        referenced_ids.add(uuid.UUID(str(constraint["reference_entity_id"])))
        relationship_ids.add(uuid.UUID(str(constraint["relationship_id"])))
    for evidence in (audit or {}).get("evidence", []):
        locator = evidence.get("source_locator") or {}
        observer_id = locator.get("observer_entity_id")
        if observer_id is not None:
            referenced_ids.add(uuid.UUID(str(observer_id)))
        for constraint in evidence.get("constraints", []):
            referenced_ids.add(uuid.UUID(str(constraint["reference_entity_id"])))
            relationship_ids.add(uuid.UUID(str(constraint["relationship_id"])))
    if hidden_ids(session, project_id, AssetKind.ENTITY, referenced_ids) or hidden_ids(
        session, project_id, AssetKind.RELATIONSHIP, relationship_ids
    ):
        raise HTTPException(status_code=404, detail="Spatial belief not found")


def _candidate_frame_path_ids(
    *,
    entity_id: uuid.UUID,
    root_entity_id: uuid.UUID,
    selected_transforms: list[SpatialFrameTransform],
    candidate_transforms_by_id: dict[uuid.UUID, SpatialFrameTransform],
    audit: dict | None,
) -> set[uuid.UUID]:
    selected_by_child = {row.child_entity_id: row for row in selected_transforms}
    paths: set[uuid.UUID] = set()
    for evidence in (audit or {}).get("evidence", []):
        candidate = candidate_transforms_by_id.get(uuid.UUID(evidence["transform_id"]))
        if candidate is None:
            raise ValueError("spatial belief evidence has no candidate transform")
        candidate_set = [
            candidate if child_id == entity_id else selected
            for child_id, selected in selected_by_child.items()
        ]
        pose = resolve_frame_poses(candidate_set, root_entity_id=root_entity_id).get(entity_id)
        if pose is not None:
            paths.update(pose.frame_path)
    if not paths:
        pose = resolve_frame_poses(
            selected_transforms,
            root_entity_id=root_entity_id,
        ).get(entity_id)
        if pose is not None:
            paths.update(pose.frame_path)
    return paths


__all__ = ["router"]
