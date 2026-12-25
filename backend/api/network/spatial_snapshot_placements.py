"""Access-filtered rendering projection for immutable spatial snapshots."""

from __future__ import annotations

import math
import uuid
from typing import Any

from sqlmodel import Session, col, select

from backend.core.ontology.branch_visibility import main_owned_clause
from backend.core.spatial.visual_node_bindings import parse_visual_node_bindings
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.site_models import SiteModelVersion, SpatialWorldSnapshot
from backend.models.projects.projects import Project
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.spatial.frame_graph import (
    SpatialFrameGraphError,
    quaternion_to_euler_degrees,
)
from backend.modules.ontology.spatial.geometry import (
    ENTITY_GEOMETRY_RENDER_MODES,
    RENDER_MODE_OVERLAY_AND_RECONSTRUCTION,
)
from backend.modules.ontology.spatial.placement_assurance import spatial_placement_assurance
from backend.modules.ontology.spatial.snapshot_integrity import verify_spatial_world_snapshot
from backend.modules.permissions.data_access.record_admission import hidden_ids


def render_snapshot_placements(
    session: Session,
    *,
    snapshot: SpatialWorldSnapshot,
    model: SiteModelVersion,
    project: Project,
) -> list[dict[str, Any]]:
    """Return only snapshot geometry whose complete frame path remains visible."""

    if not verify_spatial_world_snapshot(snapshot):
        raise ValueError("world snapshot failed integrity verification")
    payload = snapshot.snapshot
    raw_entities = payload.get("entities")
    if not isinstance(raw_entities, list):
        raise ValueError("world snapshot entities are invalid")

    entities = [_snapshot_entity(value) for value in raw_entities]
    entity_ids = {value["id"] for value in entities}
    existing_ids = set(
        session.exec(
            select(Entity.id)
            .where(col(Entity.id).in_(entity_ids))
            .where(col(Entity.project_id) == project.id)
            .where(col(Entity.tenant_id) == project.tenant_id)
            .where(col(Entity.archived_at).is_(None))
        ).all()
    )
    denied = hidden_ids(session, project.id, AssetKind.ENTITY, existing_ids)
    type_names = {value["entity_type"] for value in entities}
    types = {
        row.name: row
        for row in session.exec(
            select(EntityTypeDefinition)
            .where(col(EntityTypeDefinition.project_id) == project.id)
            .where(col(EntityTypeDefinition.name).in_(type_names))
            .where(main_owned_clause(EntityTypeDefinition))
            .where(col(EntityTypeDefinition.deprecated_at).is_(None))
        ).all()
    }

    source_file_ids = {
        uuid.UUID(str(entity["geometry"]["source_file_id"]))
        for entity in entities
        if entity["geometry"] is not None
        and entity["geometry"].get("kind") == "glb"
        and entity["geometry"].get("source_file_id")
    }
    hidden_source_file_ids = (
        {str(value) for value in hidden_ids(session, project.id, AssetKind.FILE, source_file_ids)}
        if source_file_ids
        else set()
    )
    placements: list[dict[str, Any]] = []
    for entity in entities:
        geometry = entity["geometry"]
        if geometry is None or geometry.get("kind") == "site_model":
            continue
        frame = entity["frame"]
        if frame["embedded_visual"] is not None:
            continue
        frame_path = frame["frame_path"]
        if not frame_path <= existing_ids or frame_path & denied:
            continue
        entity_type = types.get(entity["entity_type"])
        placements.append(
            {
                "id": frame["transform_id"],
                "entity_id": str(entity["id"]),
                "canonical_name": entity["canonical_name"],
                "entity_type": entity["entity_type"],
                "position": list(frame["position"]),
                "orientation_degrees": list(frame["orientation_degrees"]),
                "geometry": _geometry_response(
                    geometry,
                    project_id=project.id,
                    model_id=model.id,
                    visible_entity_ids=existing_ids - denied,
                    hidden_source_file_ids=hidden_source_file_ids,
                ),
                "render_mode": _geometry_render_mode(geometry),
                "frame_path_entity_ids": [str(value) for value in frame["ordered_path"]],
                "observed_at": frame["observed_at"],
                "confidence": frame["confidence"],
                "uncertainty": frame["uncertainty"],
                "assurance": spatial_placement_assurance(
                    geometry_kind=str(geometry.get("kind")),
                    geometry_review_status=str(geometry.get("review_status", "accepted")),
                    transform_review_status=frame["review_status"],
                    transform_source_locator=frame["source_locator"],
                ),
                "color": getattr(entity_type, "color", None),
                "icon": getattr(entity_type, "icon", None),
            }
        )
    return placements


def _snapshot_entity(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError("world snapshot entity is invalid")
    try:
        entity_id = uuid.UUID(str(value["id"]))
        entity_type = _nonempty(value["entity_type"])
        canonical_name = _nonempty(value["canonical_name"])
        frame = _snapshot_frame(value["frame"])
        geometry = value.get("geometry")
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("world snapshot entity is invalid") from exc
    if geometry is not None and not isinstance(geometry, dict):
        raise ValueError("world snapshot entity geometry is invalid")
    return {
        "id": entity_id,
        "entity_type": entity_type,
        "canonical_name": canonical_name,
        "frame": frame,
        "geometry": geometry,
    }


def _snapshot_frame(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError("world snapshot frame is invalid")
    raw_path = value.get("frame_path_entity_ids")
    if not isinstance(raw_path, list):
        raise ValueError("world snapshot frame path is invalid")
    ordered_path = tuple(uuid.UUID(str(item)) for item in raw_path)
    if not ordered_path:
        raise ValueError("world snapshot frame path is empty")
    embedded_visual = value.get("embedded_visual")
    if embedded_visual is not None:
        if not isinstance(embedded_visual, dict) or set(embedded_visual) != {
            "source_entity_id",
            "binding_id",
            "node_path",
        }:
            raise ValueError("world snapshot embedded visual frame is invalid")
        uuid.UUID(str(embedded_visual["source_entity_id"]))
        uuid.UUID(str(embedded_visual["binding_id"]))
        node_path = embedded_visual["node_path"]
        if (
            not isinstance(node_path, list)
            or not node_path
            or not all(isinstance(item, str) and item for item in node_path)
        ):
            raise ValueError("world snapshot embedded visual node path is invalid")
        metric_pose_available = value.get("metric_pose_available", False)
        if not isinstance(metric_pose_available, bool):
            raise ValueError("world snapshot embedded visual metric pose flag is invalid")
        position: tuple[float, ...] | None = None
        quaternion: tuple[float, ...] | None = None
        local_position: tuple[float, ...] | None = None
        local_quaternion: tuple[float, ...] | None = None
        if metric_pose_available:
            position = _finite_vector(value.get("position_m"), length=3, label="position")
            quaternion = _finite_vector(
                value.get("orientation_quaternion"), length=4, label="orientation"
            )
            local_position = _finite_vector(
                value.get("local_position_m"), length=3, label="local position"
            )
            local_quaternion = _finite_vector(
                value.get("local_orientation_quaternion"),
                length=4,
                label="local orientation",
            )
            try:
                quaternion_to_euler_degrees(quaternion)  # type: ignore[arg-type]
                quaternion_to_euler_degrees(local_quaternion)  # type: ignore[arg-type]
            except SpatialFrameGraphError as exc:
                raise ValueError("world snapshot embedded visual orientation is invalid") from exc
        return {
            "embedded_visual": embedded_visual,
            "ordered_path": ordered_path,
            "frame_path": set(ordered_path),
            "metric_pose_available": metric_pose_available,
            "position": position,
            "quaternion": quaternion,
            "local_position": local_position,
            "local_quaternion": local_quaternion,
        }
    position = _finite_vector(value["position_m"], length=3, label="position")
    quaternion = _finite_vector(value["orientation_quaternion"], length=4, label="orientation")
    try:
        orientation = quaternion_to_euler_degrees(quaternion)  # type: ignore[arg-type]
    except SpatialFrameGraphError as exc:
        raise ValueError("world snapshot orientation is invalid") from exc
    transform_id = value.get("transform_id")
    if transform_id is None:
        transform_id = f"snapshot:{ordered_path[0]}"
    confidence = value.get("confidence")
    if confidence is not None and (
        not isinstance(confidence, (int, float))
        or not math.isfinite(float(confidence))
        or not 0 <= float(confidence) <= 1
    ):
        raise ValueError("world snapshot frame confidence is invalid")
    return {
        "embedded_visual": None,
        "transform_id": str(transform_id),
        "position": position,
        "orientation_degrees": orientation,
        "ordered_path": ordered_path,
        "frame_path": set(ordered_path),
        "observed_at": value.get("observed_at"),
        "confidence": float(confidence) if confidence is not None else None,
        "source_locator": value.get("source_locator"),
        "review_status": str(value.get("review_status", "accepted")),
        "uncertainty": value.get("uncertainty", {"status": "unknown"}),
    }


def _geometry_response(
    geometry: dict[str, Any],
    *,
    project_id: uuid.UUID,
    model_id: uuid.UUID,
    visible_entity_ids: set[uuid.UUID],
    hidden_source_file_ids: set[str] | frozenset[str] = frozenset(),
) -> dict[str, Any]:
    kind = geometry.get("kind")
    if kind == "glb" and str(geometry.get("source_file_id")) in hidden_source_file_ids:
        # The mesh, its bounds and its file id all disclose a file this reader
        # cannot open, so the placement renders as a neutral marker instead.
        return {"kind": "box", "dimensions_m": [1.0, 1.0, 1.0], "withheld": True}
    if kind == "box":
        dimensions = _finite_vector(geometry.get("dimensions_m"), length=3, label="dimensions")
        if any(value <= 0 for value in dimensions):
            raise ValueError("world snapshot dimensions must be positive")
        return {"kind": "box", "dimensions_m": list(dimensions)}
    if kind == "glb":
        binding_id = uuid.UUID(str(geometry.get("binding_id")))
        response: dict[str, Any] = {
            "kind": "glb",
            "url": (
                f"/network/site-models/{project_id}/{model_id}/"
                f"entity-geometries/{binding_id}/content"
            ),
        }
        raw_bindings = parse_visual_node_bindings(geometry.get("visual_node_bindings"))
        response["visual_node_bindings"] = [
            {
                "entity_id": str(binding["entity_id"]),
                "node_path": binding["node_path"],
            }
            for binding in raw_bindings
            if binding["entity_id"] in visible_entity_ids
        ]
        raw_bounds = geometry.get("local_bounds_m")
        if raw_bounds is not None:
            if not isinstance(raw_bounds, dict) or raw_bounds.get("basis") != "source_visual_aabb":
                raise ValueError("world snapshot GLB bounds are invalid")
            center = _finite_vector(raw_bounds.get("center"), length=3, label="bounds center")
            dimensions = _finite_vector(
                raw_bounds.get("dimensions"), length=3, label="bounds dimensions"
            )
            if any(value <= 0 for value in dimensions):
                raise ValueError("world snapshot bounds dimensions must be positive")
            response["local_bounds_m"] = {
                "center": list(center),
                "dimensions": list(dimensions),
                "basis": "source_visual_aabb",
            }
        return response
    raise ValueError("world snapshot geometry kind is invalid")


def _geometry_render_mode(geometry: dict[str, Any]) -> str:
    value = geometry.get("render_mode", RENDER_MODE_OVERLAY_AND_RECONSTRUCTION)
    if value not in ENTITY_GEOMETRY_RENDER_MODES:
        raise ValueError("world snapshot geometry render mode is invalid")
    return str(value)


def _finite_vector(value: Any, *, length: int, label: str) -> tuple[float, ...]:
    if (
        not isinstance(value, list)
        or len(value) != length
        or not all(isinstance(item, (int, float)) and math.isfinite(float(item)) for item in value)
    ):
        raise ValueError(f"world snapshot {label} is invalid")
    return tuple(float(item) for item in value)


def _nonempty(value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("world snapshot text is invalid")
    return value


__all__ = ["render_snapshot_placements"]
