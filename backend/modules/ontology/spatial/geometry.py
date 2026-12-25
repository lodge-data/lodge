"""Bind immutable, provenance-backed render geometry to ontology entities."""

from __future__ import annotations

import math
from hashlib import sha256
from typing import Any

from sqlmodel import Session, col, select

from backend.core.ontology.branch_visibility import owned_by_clause, owner_of
from backend.core.spatial.glb_geometry import (
    glb_node_frames,
    local_bounds,
    parse_glb_scene_geometry,
)
from backend.core.spatial.visual_node_bindings import (
    parse_visual_node_bindings,
    persisted_visual_node_bindings,
)
from backend.models.file_asset import FileAsset
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.site_models import SiteModelEntityGeometry, SiteModelVersion
from backend.modules.object_storage import get_object_storage
from backend.modules.object_storage.cleanup import delete_written_keys
from backend.modules.ontology.entity_survivors import fold_targets, foldable_members_of
from backend.modules.ontology.geo.site_model_archive import (
    glb_visual_node_paths,
    site_model_archive_from_glb,
)
from backend.modules.ontology.projection.contract import ProjectionEnvelope
from backend.modules.ontology.spatial.merged_identities import (
    fold_entity,
    present_geometries,
    site_model_identity_fold,
)

MAX_GEOMETRY_DIMENSION_METRES = 1_000_000.0
RENDER_MODE_OVERLAY_AND_RECONSTRUCTION = "overlay_and_reconstruction"
RENDER_MODE_RECONSTRUCTION_ONLY = "reconstruction_only"
ENTITY_GEOMETRY_RENDER_MODES = frozenset(
    {RENDER_MODE_OVERLAY_AND_RECONSTRUCTION, RENDER_MODE_RECONSTRUCTION_ONLY}
)


def _render_mode(value: str) -> str:
    if value not in ENTITY_GEOMETRY_RENDER_MODES:
        raise ValueError("entity geometry render mode is invalid")
    return value


def _existing_geometry(
    session: Session, *, model: SiteModelVersion, entity: Entity
) -> tuple[SiteModelEntityGeometry, SiteModelEntityGeometry] | None:
    """The stored row presented for ``entity`` in ``model`` and its presented copy.

    A row stored under a member that folds onto ``entity`` counts, so a merge
    never lets a new default box displace the geometry the member carried.
    """

    members = foldable_members_of(session, canonical_ids=[entity.id]).get(entity.id, [])
    rows = list(
        session.exec(
            select(SiteModelEntityGeometry)
            .where(col(SiteModelEntityGeometry.site_model_id) == model.id)
            .where(col(SiteModelEntityGeometry.entity_id).in_([entity.id, *members]))
            .where(col(SiteModelEntityGeometry.project_branch_id) == model.project_branch_id)
        ).all()
    )
    if not rows:
        return None
    presented = present_geometries(
        rows, site_model_identity_fold(session, model=model, geometries=rows)
    )
    stored_by_id = {row.id: row for row in rows}
    match = next(row for row in presented if row.entity_id == entity.id)
    return stored_by_id[match.id], match


def _validate_scope(
    *, model: SiteModelVersion, entity: Entity, envelope: ProjectionEnvelope
) -> None:
    if model.status != "ready":
        raise ValueError("entity geometry requires a validated site model")
    if model.project_id != entity.project_id or model.project_id != envelope.project_id:
        raise ValueError("entity geometry model, entity and projection must share a project")
    if model.tenant_id != entity.tenant_id or model.tenant_id != envelope.tenant_id:
        raise ValueError("entity geometry model, entity and projection must share a tenant")
    if (
        model.project_branch_id != envelope.project_branch_id
        or owner_of(entity) != envelope.project_branch_id
    ):
        raise ValueError("entity geometry model, entity and projection must share a branch")


def _fold_binding_targets(
    session: Session, *, model: SiteModelVersion, bindings: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Bindings written for the entities that answer for their targets now."""

    targets = fold_targets(
        session, project_id=model.project_id, entity_ids={item["entity_id"] for item in bindings}
    )
    return [{**item, "entity_id": targets[item["entity_id"]]} for item in bindings]


def _validate_binding_entities(
    session: Session,
    *,
    model: SiteModelVersion,
    source_entity: Entity,
    bindings: list[dict[str, Any]],
) -> None:
    target_ids = {item["entity_id"] for item in bindings}
    if len(target_ids) != len(bindings):
        raise ValueError("visual_node_bindings name one entity more than once")
    if source_entity.id in target_ids:
        raise ValueError("visual_node_bindings cannot bind the geometry owner to its own node")
    if not target_ids:
        return
    root_entity_id = fold_targets(
        session, project_id=model.project_id, entity_ids=[model.facility_entity_id]
    )[model.facility_entity_id]
    if root_entity_id in target_ids:
        raise ValueError("visual_node_bindings cannot bind the site-model root as a subassembly")
    targets = list(
        session.exec(
            select(Entity)
            .where(col(Entity.id).in_(target_ids))
            .where(col(Entity.project_id) == model.project_id)
            .where(col(Entity.tenant_id) == model.tenant_id)
            .where(owned_by_clause(Entity, model.project_branch_id))
            .where(col(Entity.archived_at).is_(None))
        ).all()
    )
    if {target.id for target in targets} != target_ids:
        raise ValueError("visual_node_bindings reference missing or inaccessible entities")


def ensure_box_geometry(
    session: Session,
    *,
    model: SiteModelVersion,
    entity: Entity,
    dimensions_m: tuple[float, float, float],
    projection_envelope: ProjectionEnvelope,
    render_mode: str = RENDER_MODE_OVERLAY_AND_RECONSTRUCTION,
) -> SiteModelEntityGeometry:
    entity = fold_entity(session, entity)
    _validate_scope(model=model, entity=entity, envelope=projection_envelope)
    dimensions = tuple(float(value) for value in dimensions_m)
    if not all(
        math.isfinite(value) and 0 < value <= MAX_GEOMETRY_DIMENSION_METRES for value in dimensions
    ):
        raise ValueError("entity geometry dimensions must be finite positive metre values")
    render_mode = _render_mode(render_mode)
    existing = _existing_geometry(session, model=model, entity=entity)
    if existing is not None:
        stored, _presented = existing
        configured = (stored.width_m, stored.depth_m, stored.height_m)
        if (
            stored.geometry_kind != "box"
            or configured != dimensions
            or stored.render_mode != render_mode
        ):
            raise ValueError("entity geometry is immutable within a site-model version")
        return stored
    geometry = SiteModelEntityGeometry(
        tenant_id=projection_envelope.tenant_id,
        project_id=model.project_id,
        project_branch_id=projection_envelope.project_branch_id,
        site_model_id=model.id,
        entity_id=entity.id,
        geometry_kind="box",
        render_mode=render_mode,
        width_m=dimensions[0],
        depth_m=dimensions[1],
        height_m=dimensions[2],
        projection_run_id=projection_envelope.run_id,
        projector_id=projection_envelope.projector_id,
        write_scope=projection_envelope.write_scope,
        confidence=projection_envelope.confidence,
        review_status=projection_envelope.review_status,
    )
    session.add(geometry)
    session.flush()
    return geometry


def ensure_default_box_geometry(
    session: Session,
    *,
    model: SiteModelVersion,
    entity: Entity,
    dimensions_m: tuple[float, float, float],
    projection_envelope: ProjectionEnvelope,
    render_mode: str = RENDER_MODE_OVERLAY_AND_RECONSTRUCTION,
) -> SiteModelEntityGeometry:
    """Create a box fallback only when the entity has no bound geometry."""

    entity = fold_entity(session, entity)
    existing = _existing_geometry(session, model=model, entity=entity)
    if existing is not None:
        return existing[0]
    return ensure_box_geometry(
        session,
        model=model,
        entity=entity,
        dimensions_m=dimensions_m,
        projection_envelope=projection_envelope,
        render_mode=render_mode,
    )


def bind_glb_geometry(
    session: Session,
    *,
    model: SiteModelVersion,
    entity: Entity,
    source_file: FileAsset,
    projection_envelope: ProjectionEnvelope,
    render_mode: str = RENDER_MODE_OVERLAY_AND_RECONSTRUCTION,
    visual_node_bindings: list[dict[str, Any]] | None = None,
) -> SiteModelEntityGeometry:
    entity = fold_entity(session, entity)
    _validate_scope(model=model, entity=entity, envelope=projection_envelope)
    if (
        source_file.project_id != model.project_id
        or source_file.tenant_id != model.tenant_id
        or source_file.project_branch_id not in {None, model.project_branch_id}
        or source_file.deleted_at is not None
        or not source_file.blob_key
        or not source_file.content_hash
    ):
        raise ValueError("entity geometry source must be a visible immutable project file")
    render_mode = _render_mode(render_mode)
    requested_bindings = _fold_binding_targets(
        session, model=model, bindings=parse_visual_node_bindings(visual_node_bindings)
    )
    _validate_binding_entities(
        session,
        model=model,
        source_entity=entity,
        bindings=requested_bindings,
    )
    existing = _existing_geometry(session, model=model, entity=entity)
    if existing is not None:
        stored, presented = existing
        if (
            stored.geometry_kind != "glb"
            or stored.source_file_id != source_file.id
            or stored.source_content_hash != source_file.content_hash
            or stored.render_mode != render_mode
            or presented.visual_node_bindings
            != [
                {"entity_id": str(item["entity_id"]), "node_path": item["node_path"]}
                for item in requested_bindings
            ]
        ):
            raise ValueError("entity geometry is immutable within a site-model version")
        return stored
    storage = get_object_storage()
    payload = storage.get(source_file.blob_key)
    if sha256(payload).hexdigest() != source_file.content_hash:
        raise ValueError("entity geometry source bytes do not match their immutable hash")
    site_model_archive_from_glb(payload)
    visual_node_paths = glb_visual_node_paths(payload)
    persisted_bindings = persisted_visual_node_bindings(
        requested_bindings,
        available_paths=visual_node_paths,
    )
    node_frames = glb_node_frames(
        payload,
        node_paths=[item["node_path"] for item in persisted_bindings],
    )
    persisted_node_frames = [
        {
            "entity_id": item["entity_id"],
            "node_path": item["node_path"],
            "local_position_m": list(node_frames[tuple(item["node_path"])].position_m),
            "local_orientation_quaternion": list(
                node_frames[tuple(item["node_path"])].orientation_quaternion
            ),
        }
        for item in persisted_bindings
    ]
    bounds_error: str | None = None
    try:
        measured_bounds = local_bounds(parse_glb_scene_geometry(payload))
        if measured_bounds is None:
            bounds_error = "GLB geometry is degenerate or outside supported local metric bounds"
    except ValueError as exc:
        measured_bounds = None
        bounds_error = str(exc)[:512]
    geometry = SiteModelEntityGeometry(
        tenant_id=projection_envelope.tenant_id,
        project_id=model.project_id,
        project_branch_id=projection_envelope.project_branch_id,
        site_model_id=model.id,
        entity_id=entity.id,
        geometry_kind="glb",
        render_mode=render_mode,
        source_file_id=source_file.id,
        source_content_hash=source_file.content_hash,
        storage_path="pending",
        visual_node_paths=visual_node_paths,
        visual_node_bindings=persisted_bindings,
        visual_node_frames=persisted_node_frames,
        bounds_center_x_m=(measured_bounds.center_m[0] if measured_bounds else None),
        bounds_center_y_m=(measured_bounds.center_m[1] if measured_bounds else None),
        bounds_center_z_m=(measured_bounds.center_m[2] if measured_bounds else None),
        bounds_width_m=(measured_bounds.dimensions_m[0] if measured_bounds else None),
        bounds_depth_m=(measured_bounds.dimensions_m[1] if measured_bounds else None),
        bounds_height_m=(measured_bounds.dimensions_m[2] if measured_bounds else None),
        bounds_error=bounds_error,
        projection_run_id=projection_envelope.run_id,
        projector_id=projection_envelope.projector_id,
        write_scope=projection_envelope.write_scope,
        confidence=projection_envelope.confidence,
        review_status=projection_envelope.review_status,
    )
    session.add(geometry)
    session.flush()
    storage_path = f"entity-geometries/{geometry.id}.glb"
    storage_key = f"site-models/{model.id}/{storage_path}"
    written: list[str] = []
    try:
        storage.put(storage_key, payload, content_type="model/gltf-binary")
        written.append(storage_key)
        geometry.storage_path = storage_path
        session.add(geometry)
        session.flush()
    except Exception:
        delete_written_keys(storage, written)
        raise
    return geometry


__all__ = [
    "ENTITY_GEOMETRY_RENDER_MODES",
    "RENDER_MODE_OVERLAY_AND_RECONSTRUCTION",
    "RENDER_MODE_RECONSTRUCTION_ONLY",
    "bind_glb_geometry",
    "ensure_box_geometry",
    "ensure_default_box_geometry",
]
