"""Access-governed spatial frame and entity-geometry reads for site models."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field, model_validator
from sqlmodel import col, or_, select

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    parse_actor,
    verify_project_export_controls,
)
from backend.api.network.site_model_access import (
    _load_site_model,
    _require_site_model_entities,
    _require_visible_files,
    _visible_site_model_entity,
)
from backend.api.network.site_model_beliefs import router as belief_router
from backend.api.network.site_model_coverage import router as coverage_router
from backend.api.network.site_model_time import site_model_world_time
from backend.api.network.site_model_transform_reviews import router as transform_review_router
from backend.api.network.spatial_snapshot_placements import render_snapshot_placements
from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.core.ontology.branch_visibility import main_owned_clause
from backend.core.ops.audit_log import record_event
from backend.core.spatial.reconstruction import create_reconstruction_revision
from backend.core.spatial.site_model_scope import site_model_child_query
from backend.core.spatial.visual_node_bindings import visual_node_binding_entity_ids
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.site_models import (
    SiteModelEntityGeometry,
    SpatialWorldSnapshot,
)
from backend.modules.assets.types import AssetKind
from backend.modules.object_storage import ObjectNotFoundError, get_object_storage
from backend.modules.ontology.spatial.beliefs import (
    box_geometry_dimensions,
    current_frame_beliefs,
)
from backend.modules.ontology.spatial.frame_graph import (
    SpatialFrameGraphError,
    quaternion_to_euler_degrees,
    resolve_frame_poses,
)
from backend.modules.ontology.spatial.merged_identities import (
    present_geometries,
    site_model_identity_fold,
)
from backend.modules.ontology.spatial.placement_assurance import spatial_placement_assurance
from backend.modules.ontology.spatial.transform_reviews import (
    effective_transform_reviews,
    serialize_transform_review,
)
from backend.modules.ontology.spatial.uncertainty import serialize_uncertainty
from backend.modules.permissions.data_access.export_admission import require_export
from backend.modules.permissions.data_access.record_admission import hidden_ids

router = APIRouter()
router.include_router(belief_router)
router.include_router(coverage_router)
router.include_router(transform_review_router)


class VisualNodeBindingRequest(BaseModel):
    entity_id: uuid.UUID
    node_path: list[str] = Field(min_length=1, max_length=32)


class ReconstructionEntityRequest(BaseModel):
    entity_id: uuid.UUID
    name: str = Field(min_length=1, max_length=1024)
    position_m: tuple[float, float, float]
    dimensions_m: tuple[float, float, float] | None = None
    geometry_file_id: uuid.UUID | None = None
    visual_node_bindings: list[VisualNodeBindingRequest] = Field(
        default_factory=list,
        max_length=512,
    )
    orientation_degrees: tuple[float, float, float] = (0.0, 0.0, 0.0)
    confidence: float = Field(ge=0, le=1)
    evidence: str = Field(min_length=1, max_length=4000)
    uncertainty: dict[str, Any] | None = None
    render_mode: str = Field(
        default="overlay_and_reconstruction",
        pattern="^(overlay_and_reconstruction|reconstruction_only)$",
    )

    @model_validator(mode="after")
    def require_one_geometry_source(self) -> ReconstructionEntityRequest:
        if (self.dimensions_m is None) == (self.geometry_file_id is None):
            raise ValueError("provide exactly one of dimensions_m or geometry_file_id")
        if self.dimensions_m is not None and self.visual_node_bindings:
            raise ValueError("visual_node_bindings require geometry_file_id")
        return self


class ReconstructionRevisionRequest(BaseModel):
    revision_name: str = Field(min_length=1, max_length=256)
    observed_at: datetime | None = None
    entities: list[ReconstructionEntityRequest] = Field(min_length=1, max_length=100)


def _geometry_response(
    geometry: SiteModelEntityGeometry,
    *,
    project_id: uuid.UUID,
    model_id: uuid.UUID,
    visible_binding_entity_ids: set[uuid.UUID] | None = None,
    hidden_source_file_ids: set[uuid.UUID] | frozenset[uuid.UUID] = frozenset(),
) -> dict[str, Any]:
    if geometry.geometry_kind == "glb" and geometry.source_file_id in hidden_source_file_ids:
        # The mesh, its bounds and its file id all disclose a file this reader
        # cannot open, so the placement renders as a neutral marker instead.
        return {"kind": "box", "dimensions_m": [1.0, 1.0, 1.0], "withheld": True}
    if geometry.geometry_kind == "glb":
        response: dict[str, Any] = {
            "kind": "glb",
            "url": (
                f"/network/site-models/{project_id}/{model_id}/"
                f"entity-geometries/{geometry.id}/content"
            ),
            # A reconstruction revision re-binds GLB geometry by file, so
            # without this a model can be read but not written back.
            "source_file_id": str(geometry.source_file_id),
        }
        allowed = visible_binding_entity_ids or set()
        response["visual_node_bindings"] = [
            binding
            for binding in geometry.visual_node_bindings
            if uuid.UUID(str(binding["entity_id"])) in allowed
        ]
        if geometry.bounds_width_m is not None:
            response["local_bounds_m"] = {
                "center": [
                    geometry.bounds_center_x_m,
                    geometry.bounds_center_y_m,
                    geometry.bounds_center_z_m,
                ],
                "dimensions": [
                    geometry.bounds_width_m,
                    geometry.bounds_depth_m,
                    geometry.bounds_height_m,
                ],
                "basis": "source_visual_aabb",
            }
        return response
    return {
        "kind": "box",
        "dimensions_m": [geometry.width_m, geometry.depth_m, geometry.height_m],
    }


def _require_exportable_geometry_files(
    session, project_id: uuid.UUID, file_ids: set[uuid.UUID]
) -> None:
    """Binding a file as geometry publishes its mesh to every reader of the entity.

    That is a release of the file's content beyond its own access rules, so the
    caller must be able to export each file, not only read it.
    """
    for file_id in sorted(file_ids, key=str):
        require_export(session, project_id, AssetKind.FILE, file_id)


@router.get("/site-models/{model_id}/placements")
def list_site_model_entity_placements(
    model_id: uuid.UUID,
    as_of_epoch_seconds: float | None = None,
    user: AuthUser = Depends(get_current_user),
) -> dict[str, Any]:
    """Return root-resolved poses and immutable geometry for visible entities."""

    as_of = site_model_world_time(as_of_epoch_seconds)
    with get_session() as session:
        model, project, _capabilities = _load_site_model(
            session,
            model_id=model_id,
            user=user,
            required_capability="ontology.data.read",
        )
        stored_geometries = list(
            session.exec(site_model_child_query(SiteModelEntityGeometry, model=model)).all()
        )
        try:
            # Rows stored under merged members are placed on their survivors.
            identity_fold = site_model_identity_fold(
                session, model=model, geometries=stored_geometries
            )
            geometries = {
                row.entity_id: row for row in present_geometries(stored_geometries, identity_fold)
            }
            belief_result = current_frame_beliefs(
                session,
                model=model,
                as_of=as_of,
                geometry_dimensions=box_geometry_dimensions(list(geometries.values())),
                identity_fold=identity_fold,
            )
            resolved = resolve_frame_poses(
                belief_result.transforms,
                root_entity_id=belief_result.root_entity_id,
            )
        except (SpatialFrameGraphError, ValueError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        # A member that may not fold is placed as itself; its Main row is
        # archived by the merge, which does not make it inactive here.
        merged_away = belief_result.identity_fold.merged_away
        frame_ids = {
            frame_id
            for entity_id in geometries.keys() & resolved.keys()
            for frame_id in resolved[entity_id].frame_path
        }
        binding_entity_ids = set().union(
            *(
                visual_node_binding_entity_ids(geometry.visual_node_bindings)
                for geometry in geometries.values()
            )
        )
        cited_entity_ids = frame_ids | binding_entity_ids
        denied = hidden_ids(session, project.id, AssetKind.ENTITY, cited_entity_ids)
        active_frame_ids = (
            set(
                session.exec(
                    select(Entity.id)
                    .where(col(Entity.id).in_(cited_entity_ids))
                    .where(col(Entity.project_id) == project.id)
                    .where(or_(col(Entity.archived_at).is_(None), col(Entity.id).in_(merged_away)))
                ).all()
            )
            if cited_entity_ids
            else set()
        )
        visible_binding_entity_ids = binding_entity_ids & active_frame_ids - denied
        visible_ids = {
            entity_id
            for entity_id in geometries.keys() & resolved.keys()
            if set(resolved[entity_id].frame_path) <= active_frame_ids
            and not set(resolved[entity_id].frame_path) & denied
        }
        entities = (
            {
                entity.id: entity
                for entity in session.exec(
                    select(Entity)
                    .where(col(Entity.id).in_(visible_ids))
                    .where(col(Entity.project_id) == project.id)
                    .where(or_(col(Entity.archived_at).is_(None), col(Entity.id).in_(merged_away)))
                ).all()
            }
            if visible_ids
            else {}
        )
        entity_type_names = {entity.entity_type for entity in entities.values()}
        types = (
            {
                row.name: row
                for row in session.exec(
                    select(EntityTypeDefinition)
                    .where(col(EntityTypeDefinition.project_id) == project.id)
                    .where(col(EntityTypeDefinition.name).in_(entity_type_names))
                    .where(main_owned_clause(EntityTypeDefinition))
                    .where(col(EntityTypeDefinition.deprecated_at).is_(None))
                ).all()
            }
            if entity_type_names
            else {}
        )
        placements = []
        source_file_ids = {
            geometry.source_file_id
            for geometry in geometries.values()
            if geometry.geometry_kind == "glb" and geometry.source_file_id is not None
        }
        hidden_source_file_ids = (
            set(hidden_ids(session, project.id, AssetKind.FILE, source_file_ids))
            if source_file_ids
            else set()
        )
        effective_reviews = effective_transform_reviews(
            session,
            (item.transform for item in resolved.values()),
        )
        for entity_id, entity in sorted(entities.items(), key=lambda item: str(item[0])):
            item = resolved[entity_id]
            transform_review = effective_reviews[item.transform.id]
            placements.append(
                {
                    "id": str(item.transform.id),
                    "entity_id": str(entity_id),
                    "canonical_name": entity.canonical_name,
                    "entity_type": entity.entity_type,
                    "position": list(item.pose.position),
                    "orientation_degrees": list(quaternion_to_euler_degrees(item.pose.quaternion)),
                    "geometry": _geometry_response(
                        geometries[entity_id],
                        project_id=project.id,
                        model_id=model.id,
                        visible_binding_entity_ids=visible_binding_entity_ids,
                        hidden_source_file_ids=hidden_source_file_ids,
                    ),
                    "render_mode": geometries[entity_id].render_mode,
                    "frame_path_entity_ids": [str(value) for value in item.frame_path],
                    "observed_at": item.transform.observed_at,
                    "confidence": item.confidence,
                    "uncertainty": serialize_uncertainty(
                        item.uncertainty,
                        missing_transform_ids=item.missing_uncertainty_transform_ids,
                        incompatible=item.incompatible_uncertainty_distributions,
                    ),
                    "assurance": spatial_placement_assurance(
                        geometry_kind=geometries[entity_id].geometry_kind,
                        geometry_review_status=geometries[entity_id].review_status,
                        transform_review_status=item.transform.review_status,
                        transform_source_locator=item.transform.source_locator,
                    ),
                    "placement_review": serialize_transform_review(transform_review.review),
                    "belief": _belief_summary(belief_result.audit_by_entity.get(entity_id)),
                    "color": getattr(types.get(entity.entity_type), "color", None),
                    "icon": getattr(types.get(entity.entity_type), "icon", None),
                }
            )
        return {"as_of": as_of, "placements": placements}


def _belief_summary(belief: dict[str, Any] | None) -> dict[str, Any] | None:
    if belief is None:
        return None
    return {
        key: belief[key]
        for key in (
            "method",
            "status",
            "evidence_count",
            "included_evidence_count",
            "tolerance_m",
            "orientation_tolerance_degrees",
            "max_residual_m",
            "max_orientation_residual_degrees",
        )
    }


@router.get("/spatial-world-snapshots/{snapshot_id}/placements")
def list_spatial_world_snapshot_placements(
    snapshot_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> dict[str, Any]:
    """Return the exact scene frozen for a physical operation, as the caller may see it."""

    with get_session() as session:
        snapshot = session.get(SpatialWorldSnapshot, snapshot_id)
        if snapshot is None or snapshot.project_branch_id != current_project_branch_id():
            raise HTTPException(status_code=404, detail="World snapshot not found")
        model, project, _capabilities = _load_site_model(
            session,
            model_id=snapshot.site_model_id,
            user=user,
            required_capability="ontology.data.read",
        )
        if (
            snapshot.project_id != project.id
            or snapshot.tenant_id != project.tenant_id
            or snapshot.project_branch_id != model.project_branch_id
            or snapshot.site_model_id != model.id
        ):
            raise HTTPException(status_code=404, detail="World snapshot not found")
        try:
            placements = render_snapshot_placements(
                session,
                snapshot=snapshot,
                model=model,
                project=project,
            )
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {
            "snapshot": {
                "id": str(snapshot.id),
                "site_model_id": str(snapshot.site_model_id),
                "source_operation_run_id": (
                    str(snapshot.source_operation_run_id)
                    if snapshot.source_operation_run_id
                    else None
                ),
                "label": snapshot.label,
                "captured_at": snapshot.captured_at,
                "content_hash": snapshot.content_hash,
            },
            "placements": placements,
        }


@router.post("/site-models/{model_id}/reconstruction-revisions")
def create_site_model_reconstruction_revision(
    model_id: uuid.UUID,
    request: ReconstructionRevisionRequest,
    user: AuthUser = Depends(get_current_user),
) -> dict[str, Any]:
    """Persist a complete CAD-style reconstruction as one branch revision."""
    if current_project_branch_id() is None:
        raise HTTPException(status_code=409, detail="Reconstruction editing requires a branch")
    with get_session() as session:
        source, project, _capabilities = _load_site_model(
            session,
            model_id=model_id,
            user=user,
            required_capability="ontology.data.write",
            allow_inherited_write=True,
        )
        specs = [item.model_dump(mode="json") for item in request.entities]
        geometry_file_ids = {
            item.geometry_file_id for item in request.entities if item.geometry_file_id is not None
        }
        if geometry_file_ids:
            verify_project_export_controls(
                session,
                project.id,
                user,
                operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
            )
            _require_exportable_geometry_files(session, project.id, geometry_file_ids)
        requested_entity_ids = {item.entity_id for item in request.entities} | {
            binding.entity_id for item in request.entities for binding in item.visual_node_bindings
        }
        _require_site_model_entities(
            session, project=project, entity_ids=requested_entity_ids, operation="write"
        )
        source_id = source.id
        try:
            revision = create_reconstruction_revision(
                session,
                project_id=project.id,
                source=source,
                revision_name=request.revision_name,
                specs=specs,
                actor_id=parse_actor(user),
                trigger_kind="manual_spatial_reconstruction",
                projector_id="manual_spatial_reconstruction",
                observed_at=request.observed_at,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        record_event(
            session=session,
            event_type="geo.site_model.reconstruction_revision.create",
            actor=user,
            target_type="site_model",
            target_id=str(revision.id),
            details={
                "project_id": str(project.id),
                "source_site_model_id": str(source_id),
                "entity_count": len(specs),
            },
            required=True,
        )
        session.commit()
        return {
            "id": str(revision.id),
            "name": revision.name,
            "version": revision.version,
            "observed_at": revision.observed_at,
            "entity_count": len(specs),
        }


@router.get("/site-models/{project_id}/{model_id}/entity-geometries/{geometry_id}/content")
def read_site_model_entity_geometry(
    project_id: uuid.UUID,
    model_id: uuid.UUID,
    geometry_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> Response:
    with get_session() as session:
        model, project, _capabilities = _load_site_model(
            session,
            model_id=model_id,
            user=user,
            required_capability="ontology.data.read",
        )
        geometry = session.exec(
            site_model_child_query(SiteModelEntityGeometry, model=model).where(
                col(SiteModelEntityGeometry.id) == geometry_id
            )
        ).first()
        if (
            model.project_id != project_id
            or geometry is None
            or geometry.project_id != project.id
            or geometry.site_model_id != model.id
            or geometry.project_branch_id != model.project_branch_id
            or geometry.geometry_kind != "glb"
            or not geometry.storage_path
        ):
            raise HTTPException(status_code=404, detail="Entity geometry not found")
        _visible_site_model_entity(
            session,
            project=project,
            entity_id=geometry.entity_id,
        )
        if geometry.source_file_id is None:
            raise HTTPException(status_code=404, detail="Entity geometry not found")
        _require_visible_files(session, project=project, file_ids={geometry.source_file_id})
        try:
            from backend.core.middleware.tenant_context import tenant_scope

            with tenant_scope(model.tenant_id):
                payload = get_object_storage().get(
                    f"site-models/{model.id}/{geometry.storage_path}"
                )
        except ObjectNotFoundError as exc:
            raise HTTPException(status_code=404, detail="Entity geometry not found") from exc
        return Response(
            content=payload,
            media_type="model/gltf-binary",
            headers={
                "Cache-Control": "private, max-age=31536000, immutable",
                "X-Content-Type-Options": "nosniff",
            },
        )


__all__ = ["router"]
