"""Source-derived metric frames for ontology entities embedded in GLB nodes."""

from __future__ import annotations

import uuid
from typing import Any

from backend.models.knowledge.site_models import SiteModelEntityGeometry
from backend.modules.ontology.spatial.frame_graph import (
    ResolvedFramePose,
    SpatialPose,
    compose_pose,
)


def embedded_visual_frames(
    *,
    geometries: list[SiteModelEntityGeometry],
    resolved: dict[uuid.UUID, ResolvedFramePose],
) -> dict[uuid.UUID, dict[str, Any]]:
    """Compose immutable GLB node frames with each geometry owner's pose."""

    result: dict[uuid.UUID, dict[str, Any]] = {}
    geometry_owner_ids = {geometry.entity_id for geometry in geometries}
    for geometry in geometries:
        owner = resolved.get(geometry.entity_id)
        owner_pose = (
            owner.pose
            if owner is not None
            else SpatialPose(position=(0.0, 0.0, 0.0), quaternion=(0.0, 0.0, 0.0, 1.0))
        )
        node_frames = {
            uuid.UUID(str(item["entity_id"])): item
            for item in geometry.visual_node_frames
        }
        for binding in geometry.visual_node_bindings:
            target_id = uuid.UUID(str(binding["entity_id"]))
            if target_id in geometry_owner_ids:
                raise ValueError("an embedded visual entity cannot also own spatial geometry")
            if target_id in result:
                raise ValueError(
                    "an entity may be bound to only one visual node in a spatial world"
                )
            owner_path = owner.frame_path if owner else [geometry.entity_id]
            result[target_id] = {
                "source_entity_id": str(geometry.entity_id),
                "binding_id": str(geometry.id),
                "node_path": binding["node_path"],
                "frame_path_entity_ids": [
                    str(target_id),
                    *(str(value) for value in owner_path),
                ],
            }
            node_frame = node_frames.get(target_id)
            if node_frame is None or node_frame.get("node_path") != binding["node_path"]:
                continue
            local_pose = SpatialPose(
                position=tuple(node_frame["local_position_m"]),
                quaternion=tuple(node_frame["local_orientation_quaternion"]),
            )
            world_pose = compose_pose(owner_pose, local_pose)
            result[target_id].update(
                {
                    "local_position_m": list(local_pose.position),
                    "local_orientation_quaternion": list(local_pose.quaternion),
                    "position_m": list(world_pose.position),
                    "orientation_quaternion": list(world_pose.quaternion),
                }
            )
    return result


def embedded_visual_frame_payload(
    embedded_visual: dict[str, Any],
    *,
    constraint_audits: list[dict[str, Any]],
) -> dict[str, Any]:
    frame_path = embedded_visual["frame_path_entity_ids"]
    identity = {
        key: value
        for key, value in embedded_visual.items()
        if key
        not in {
            "frame_path_entity_ids",
            "position_m",
            "orientation_quaternion",
            "local_position_m",
            "local_orientation_quaternion",
        }
    }
    if "position_m" not in embedded_visual:
        return {
            "root": False,
            "embedded_visual": identity,
            "frame_path_entity_ids": frame_path,
            "metric_pose_available": False,
            "metric_pose_unavailable_reason": "source_node_frame_not_materialized",
            "constraints": constraint_audits,
        }
    return {
        "root": False,
        "embedded_visual": identity,
        "frame_path_entity_ids": frame_path,
        "metric_pose_available": True,
        "local_position_m": embedded_visual["local_position_m"],
        "local_orientation_quaternion": embedded_visual["local_orientation_quaternion"],
        "position_m": embedded_visual["position_m"],
        "orientation_quaternion": embedded_visual["orientation_quaternion"],
        "constraints": constraint_audits,
    }


__all__ = ["embedded_visual_frame_payload", "embedded_visual_frames"]
