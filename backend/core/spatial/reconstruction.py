"""Shared governed service for immutable spatial reconstruction revisions."""

from __future__ import annotations

import math
import uuid
from datetime import datetime
from typing import Any

from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import branch_scope_clause, current_project_branch_id
from backend.core.spatial.site_model_time import site_model_observed_at
from backend.core.spatial.visual_node_bindings import (
    parse_visual_node_bindings,
    visual_node_binding_entity_ids,
)
from backend.models.file_asset import FileAsset
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.site_models import SiteModelVersion
from backend.models.project_branches import ProjectBranchChange
from backend.models.projects.projects import get_project_tenant_id
from backend.modules.assets import AssetKind
from backend.modules.object_storage import get_object_storage
from backend.modules.object_storage.cleanup import delete_written_keys
from backend.modules.object_storage.transaction_writes import track_transaction_writes
from backend.modules.ontology.geo.site_models import (
    activate_site_model,
    site_model_asset_owner_id,
)
from backend.modules.ontology.operations.object_state import ensure_branch_entity
from backend.modules.ontology.projection.contract import (
    REVIEW_STATUS_ACCEPTED,
    ProjectionEnvelope,
    complete_projection_run,
    start_projection_run,
)
from backend.modules.ontology.spatial.geometry import (
    ENTITY_GEOMETRY_RENDER_MODES,
    RENDER_MODE_OVERLAY_AND_RECONSTRUCTION,
    bind_glb_geometry,
    ensure_box_geometry,
)
from backend.modules.ontology.spatial.merged_identities import (
    next_site_model_version,
    spatial_identity_fold,
)
from backend.modules.ontology.spatial.placements import place_entity, set_frame_transform
from backend.modules.ontology.spatial.uncertainty import normalize_transform_uncertainty

MAX_RECONSTRUCTION_ENTITIES = 100


def _load_visible_entities(
    session: Session,
    *,
    project_id: uuid.UUID,
    entity_ids: set[uuid.UUID],
) -> dict[uuid.UUID, Entity]:
    """Resolve logical entity ids to their visible branch working copies in two queries."""

    branch_id = current_project_branch_id()
    physical_ids: dict[uuid.UUID, uuid.UUID | None] = {
        entity_id: entity_id for entity_id in entity_ids
    }
    if branch_id is not None:
        changes = session.exec(
            select(ProjectBranchChange)
            .where(col(ProjectBranchChange.branch_id) == branch_id)
            .where(col(ProjectBranchChange.resource_kind) == AssetKind.ENTITY.value)
            .where(col(ProjectBranchChange.logical_resource_id).in_(entity_ids))
            .execution_options(include_all_project_branches=True)
        ).all()
        for change in changes:
            physical_ids[change.logical_resource_id] = (
                None if change.change_type == "deleted" else change.resource_id
            )
    wanted_ids = {entity_id for entity_id in physical_ids.values() if entity_id is not None}
    rows = {
        entity.id: entity
        for entity in session.exec(
            select(Entity)
            .where(col(Entity.id).in_(wanted_ids))
            .where(col(Entity.project_id) == project_id)
            .where(col(Entity.archived_at).is_(None))
            .execution_options(include_all_project_branches=True)
        ).all()
    }
    return {
        logical_id: rows[physical_id]
        for logical_id, physical_id in physical_ids.items()
        if physical_id is not None and physical_id in rows
    }


def _vector(
    item: dict[str, Any], key: str, *, positive: bool = False
) -> tuple[float, float, float]:
    value = item.get(key)
    if not isinstance(value, list) or len(value) != 3:
        raise ValueError(f"{key} must contain exactly three numbers")
    if any(
        isinstance(component, bool)
        or not isinstance(component, (int, float))
        or not math.isfinite(float(component))
        for component in value
    ):
        raise ValueError(f"{key} must contain exactly three finite numbers")
    result = (float(value[0]), float(value[1]), float(value[2]))
    if positive and any(component <= 0 for component in result):
        raise ValueError(f"{key} values must be positive")
    return result


def parse_reconstruction_entities(specs: Any) -> list[dict[str, Any]]:
    if not isinstance(specs, list) or not specs:
        raise ValueError("entities must be a non-empty complete reconstruction")
    if len(specs) > MAX_RECONSTRUCTION_ENTITIES:
        raise ValueError(
            f"a reconstruction revision supports at most {MAX_RECONSTRUCTION_ENTITIES} entities"
        )
    parsed = []
    for index, item in enumerate(specs):
        if not isinstance(item, dict):
            raise ValueError(f"entities[{index}] must be an object")
        raw_confidence = item.get("confidence")
        if isinstance(raw_confidence, bool) or not isinstance(raw_confidence, (int, float)):
            raise ValueError(f"entities[{index}] requires confidence [0,1] and evidence")
        confidence = float(raw_confidence)
        evidence = str(item.get("evidence") or "").strip()
        name = str(item.get("name") or "").strip()
        if not math.isfinite(confidence) or not 0 <= confidence <= 1 or not evidence:
            raise ValueError(f"entities[{index}] requires confidence [0,1] and evidence")
        if not name:
            raise ValueError(f"entities[{index}] requires name")
        has_dimensions = item.get("dimensions_m") is not None
        has_geometry_file = item.get("geometry_file_id") is not None
        if has_dimensions == has_geometry_file:
            raise ValueError(
                f"entities[{index}] must provide exactly one of dimensions_m or geometry_file_id"
            )
        visual_node_bindings = parse_visual_node_bindings(item.get("visual_node_bindings"))
        if has_dimensions and visual_node_bindings:
            raise ValueError(f"entities[{index}] visual_node_bindings require geometry_file_id")
        render_mode = str(item.get("render_mode") or RENDER_MODE_OVERLAY_AND_RECONSTRUCTION)
        if render_mode not in ENTITY_GEOMETRY_RENDER_MODES:
            raise ValueError(f"entities[{index}] has an invalid render_mode")
        parsed.append(
            {
                "entity_id": uuid.UUID(str(item.get("entity_id"))),
                "name": name,
                "position": _vector(item, "position_m"),
                "dimensions": (
                    _vector(item, "dimensions_m", positive=True) if has_dimensions else None
                ),
                "geometry_file_id": (
                    uuid.UUID(str(item["geometry_file_id"])) if has_geometry_file else None
                ),
                "orientation": _vector(item, "orientation_degrees")
                if item.get("orientation_degrees") is not None
                else (0.0, 0.0, 0.0),
                "confidence": confidence,
                "evidence": evidence,
                "render_mode": render_mode,
                "visual_node_bindings": visual_node_bindings,
                "uncertainty": normalize_transform_uncertainty(item.get("uncertainty")),
            }
        )
    return parsed


def _load_geometry_files(
    session: Session,
    *,
    project_id: uuid.UUID,
    parsed: list[dict[str, Any]],
) -> dict[uuid.UUID, FileAsset]:
    file_ids = {item["geometry_file_id"] for item in parsed if item["geometry_file_id"] is not None}
    if not file_ids:
        return {}
    files = {
        file.id: file
        for file in session.exec(
            select(FileAsset)
            .where(col(FileAsset.id).in_(file_ids))
            .where(col(FileAsset.project_id) == project_id)
            .where(col(FileAsset.deleted_at).is_(None))
            .where(branch_scope_clause(FileAsset))
        ).all()
    }
    if set(files) != file_ids:
        raise ValueError("one or more entity geometry files are missing or inaccessible")
    return files


def _validate_projection_source_file(
    session: Session,
    *,
    project_id: uuid.UUID,
    file_id: uuid.UUID | None,
) -> None:
    if file_id is None:
        return
    source = session.exec(
        select(FileAsset)
        .where(col(FileAsset.id) == file_id)
        .where(col(FileAsset.project_id) == project_id)
        .where(col(FileAsset.deleted_at).is_(None))
        .where(branch_scope_clause(FileAsset))
    ).first()
    if source is None:
        raise ValueError("projection source file is missing or inaccessible")


def _project_entities(
    session: Session,
    *,
    revision: SiteModelVersion,
    entities: dict[uuid.UUID, Entity],
    geometry_files: dict[uuid.UUID, FileAsset],
    parsed: list[dict[str, Any]],
    envelope: ProjectionEnvelope,
) -> list[str]:
    root_entity = session.get(Entity, revision.facility_entity_id)
    if root_entity is None:
        raise ValueError("site-model root entity not found")
    written_keys: list[str] = []
    try:
        for item in parsed:
            entity = entities[item["entity_id"]]
            geometry_file_id = item["geometry_file_id"]
            if entity.id == root_entity.id:
                if geometry_file_id is None:
                    ensure_box_geometry(
                        session,
                        model=revision,
                        entity=entity,
                        dimensions_m=item["dimensions"],
                        projection_envelope=envelope,
                        render_mode=item["render_mode"],
                    )
                    continue
                geometry = bind_glb_geometry(
                    session,
                    model=revision,
                    entity=entity,
                    source_file=geometry_files[geometry_file_id],
                    projection_envelope=envelope,
                    render_mode=item["render_mode"],
                    visual_node_bindings=[
                        {
                            "entity_id": entities[binding["entity_id"]].id,
                            "node_path": binding["node_path"],
                        }
                        for binding in item["visual_node_bindings"]
                    ],
                )
                if not geometry.storage_path:
                    raise ValueError("entity geometry binding did not produce immutable storage")
                written_keys.append(f"site-models/{revision.id}/{geometry.storage_path}")
                continue
            if geometry_file_id is None:
                place_entity(
                    session,
                    model=revision,
                    entity=entity,
                    x_m=item["position"][0],
                    y_m=item["position"][1],
                    z_m=item["position"][2],
                    observed_at=revision.observed_at,
                    projection_envelope=envelope,
                    dimensions_m=item["dimensions"],
                    orientation_degrees=item["orientation"],
                    render_mode=item["render_mode"],
                    uncertainty=item["uncertainty"],
                )
                continue
            set_frame_transform(
                session,
                model=revision,
                child=entity,
                parent=root_entity,
                position_m=item["position"],
                observed_at=revision.observed_at,
                projection_envelope=envelope,
                orientation_degrees=item["orientation"],
                uncertainty=item["uncertainty"],
            )
            geometry = bind_glb_geometry(
                session,
                model=revision,
                entity=entity,
                source_file=geometry_files[geometry_file_id],
                projection_envelope=envelope,
                render_mode=item["render_mode"],
                visual_node_bindings=[
                    {
                        "entity_id": entities[binding["entity_id"]].id,
                        "node_path": binding["node_path"],
                    }
                    for binding in item["visual_node_bindings"]
                ],
            )
            if not geometry.storage_path:
                raise ValueError("entity geometry binding did not produce immutable storage")
            written_keys.append(f"site-models/{revision.id}/{geometry.storage_path}")
    except Exception:
        delete_written_keys(get_object_storage(), written_keys)
        raise
    return written_keys


def create_reconstruction_revision(
    session: Session,
    *,
    project_id: uuid.UUID,
    source: SiteModelVersion,
    revision_name: str,
    specs: list[dict[str, Any]],
    actor_id: uuid.UUID | None,
    trigger_kind: str,
    projector_id: str,
    observed_at: datetime | str | None = None,
    projection_source_file_id: uuid.UUID | None = None,
    projection_metadata: dict[str, Any] | None = None,
    commit: bool = True,
) -> SiteModelVersion:
    """Create, validate, project, and activate one complete reconstruction."""
    parsed = parse_reconstruction_entities(specs)
    name = revision_name.strip()
    if not name:
        raise ValueError("revision_name is required")
    if source.project_id != project_id or source.status != "ready":
        raise ValueError("site model is not a ready model in this project")
    _validate_projection_source_file(
        session,
        project_id=project_id,
        file_id=projection_source_file_id,
    )
    source_manifest = dict(source.manifest or {})
    source_paths = source_manifest.get("paths")
    if not source_manifest.get("root") or not isinstance(source_paths, list) or not source_paths:
        raise ValueError("site model has no validated render assets")
    branch_id = current_project_branch_id()
    # Ids given as merged members are reconstructed on the entities that
    # answer for them now, the source model's facility included.
    identity_fold = spatial_identity_fold(
        session,
        project_id=project_id,
        entity_ids={
            source.facility_entity_id,
            *(item["entity_id"] for item in parsed),
            *(binding["entity_id"] for item in parsed for binding in item["visual_node_bindings"]),
        },
    )
    parsed = [
        {
            **item,
            "entity_id": identity_fold.of(item["entity_id"]),
            "visual_node_bindings": [
                {**binding, "entity_id": identity_fold.of(binding["entity_id"])}
                for binding in item["visual_node_bindings"]
            ],
        }
        for item in parsed
    ]
    source_root_id = identity_fold.of(source.facility_entity_id)
    source_root = _load_visible_entities(
        session,
        project_id=project_id,
        entity_ids={source_root_id},
    ).get(source_root_id)
    if (
        source_root is None
        or source_root.project_id != project_id
        or source_root.archived_at is not None
    ):
        raise ValueError("site-model root entity is missing or inaccessible")
    resolved_root = ensure_branch_entity(session, source_root)
    geometry_entity_ids = {item["entity_id"] for item in parsed}
    if len(geometry_entity_ids) != len(parsed):
        raise ValueError("a reconstruction revision may place each entity only once")
    binding_id_groups = [
        visual_node_binding_entity_ids(item["visual_node_bindings"]) for item in parsed
    ]
    binding_entity_ids = set().union(*binding_id_groups)
    if len(binding_entity_ids) != sum(len(group) for group in binding_id_groups):
        raise ValueError("an entity may be bound to only one visual node in a reconstruction")
    if geometry_entity_ids & binding_entity_ids:
        raise ValueError("visual_node_bindings targets cannot also own reconstruction geometry")
    requested_entity_ids = geometry_entity_ids | binding_entity_ids
    loaded_entities = _load_visible_entities(
        session,
        project_id=project_id,
        entity_ids=requested_entity_ids,
    )
    if len(loaded_entities) != len(requested_entity_ids):
        raise ValueError("one or more reconstruction entities are missing or inaccessible")
    entities = {
        entity_id: (
            resolved_root if entity_id == source_root_id else ensure_branch_entity(session, entity)
        )
        for entity_id, entity in loaded_entities.items()
    }
    geometry_files = _load_geometry_files(session, project_id=project_id, parsed=parsed)
    version = next_site_model_version(
        session,
        project_id=project_id,
        facility_entity_id=resolved_root.id,
        owner=branch_id,
    )
    revision = SiteModelVersion(
        tenant_id=source.tenant_id,
        project_id=source.project_id,
        project_branch_id=branch_id,
        facility_entity_id=resolved_root.id,
        source_file_id=source.source_file_id,
        created_by=actor_id,
        name=name,
        version=version,
        source_format=source.source_format,
        observed_at=site_model_observed_at(observed_at),
        status="ready",
        progress={"stage": "ready", "completed": len(source_paths), "total": len(source_paths)},
        manifest={
            **source_manifest,
            "asset_source_model_id": str(site_model_asset_owner_id(source)),
        },
    )
    session.add(revision)
    session.flush()
    resolved_specs = []
    for spec, item in zip(specs, parsed, strict=True):
        resolved_specs.append(
            {
                **spec,
                "entity_id": str(entities[item["entity_id"]].id),
                "visual_node_bindings": [
                    {
                        "entity_id": str(entities[binding["entity_id"]].id),
                        "node_path": binding["node_path"],
                    }
                    for binding in item["visual_node_bindings"]
                ],
            }
        )
    tenant_id = get_project_tenant_id(session, project_id)
    run, envelope = start_projection_run(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        source_asset_kind=AssetKind.FILE,
        source_asset_id=projection_source_file_id or source.source_file_id,
        trigger_kind=trigger_kind,
        projector_id=projector_id,
        write_scope=f"{projector_id}:{revision.id}",
        actor_id=actor_id,
        confidence=min(item["confidence"] for item in parsed),
        review_status=REVIEW_STATUS_ACCEPTED,
        metadata={
            **dict(projection_metadata or {}),
            "source_site_model_id": str(source.id),
            "complete_entities": resolved_specs,
        },
    )
    written_geometry_keys: list[str] = []
    try:
        written_geometry_keys = _project_entities(
            session,
            revision=revision,
            entities=entities,
            geometry_files=geometry_files,
            parsed=parsed,
            envelope=envelope,
        )
        complete_projection_run(
            session,
            run,
            metadata={
                **dict(projection_metadata or {}),
                "site_model_id": str(revision.id),
                "complete_entities": resolved_specs,
            },
        )
        activate_site_model(session, model=revision)
        track_transaction_writes(session, written_geometry_keys)
        if commit:
            session.commit()
    except Exception:
        if commit:
            session.rollback()
        else:
            delete_written_keys(get_object_storage(), written_geometry_keys)
        raise
    return revision


__all__ = [
    "MAX_RECONSTRUCTION_ENTITIES",
    "create_reconstruction_revision",
    "parse_reconstruction_entities",
]
