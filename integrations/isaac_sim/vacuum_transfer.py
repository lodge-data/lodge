#!/usr/bin/env python3
"""Transfer one ontology-bound payload with a configured vacuum-tool proxy."""

from __future__ import annotations

import argparse
import json
import math
import traceback
from pathlib import Path
from typing import Any

try:
    from .articulation_contract import (
        PHYSICS_SCENE_INPUT,
        layer_asset_dependencies,
        validate_composition_closed_usda,
    )
    from .bound_physics_stage import entity_root, export_continued_stage, observation_prim
    from .franka_pick_place import EventWriter, _world_observation
    from .line_of_sight_sensor import physx_raycast_closest
    from .task_input_artifacts import verified_input_path
    from .vacuum_transfer_contract import parse_vacuum_transfer
    from .world_scene import materialize_world_scene, role_entity
except ImportError:
    from articulation_contract import (
        PHYSICS_SCENE_INPUT,
        layer_asset_dependencies,
        validate_composition_closed_usda,
    )
    from bound_physics_stage import entity_root, export_continued_stage, observation_prim
    from franka_pick_place import EventWriter, _world_observation
    from line_of_sight_sensor import physx_raycast_closest
    from task_input_artifacts import verified_input_path
    from vacuum_transfer_contract import parse_vacuum_transfer
    from world_scene import materialize_world_scene, role_entity

USD_CONTENT_TYPES = frozenset({"application/vnd.pixar.usd", "model/vnd.usda"})


def _position(entity: dict[str, Any], *, label: str) -> list[float]:
    frame = entity.get("frame")
    value = frame.get("position_m") if isinstance(frame, dict) else None
    if not isinstance(value, list) or len(value) != 3:
        raise ValueError(f"{label} has no three-dimensional position")
    result = [float(component) for component in value]
    if not all(math.isfinite(component) for component in result):
        raise ValueError(f"{label} position must be finite")
    return result


def _dimensions(entity: dict[str, Any], *, label: str) -> list[float]:
    geometry = entity.get("geometry")
    value = geometry.get("dimensions_m") if isinstance(geometry, dict) else None
    if not isinstance(value, list) or len(value) != 3:
        raise ValueError(f"{label} requires box dimensions")
    result = [float(component) for component in value]
    if not all(math.isfinite(component) and 0.001 <= component <= 10.0 for component in result):
        raise ValueError(f"{label} dimensions are outside supported bounds")
    return result


def _prim_position(stage: Any, prim: Any) -> list[float]:
    from pxr import UsdGeom

    value = UsdGeom.XformCache().GetLocalToWorldTransform(prim).ExtractTranslation()
    return [float(value[index]) for index in range(3)]


def _rigid_pose(rigid_prim: Any) -> tuple[list[float], list[float]]:
    positions, orientations_wxyz = rigid_prim.get_world_poses()
    position = [float(value) for value in positions.numpy()[0].tolist()]
    orientation_wxyz = [float(value) for value in orientations_wxyz.numpy()[0].tolist()]
    orientation_xyzw = [
        orientation_wxyz[1],
        orientation_wxyz[2],
        orientation_wxyz[3],
        orientation_wxyz[0],
    ]
    return position, orientation_xyzw


def _unit_offset(start: list[float], end: list[float]) -> tuple[list[float], float]:
    offset = [end[index] - start[index] for index in range(3)]
    distance = math.sqrt(sum(component * component for component in offset))
    if not math.isfinite(distance) or distance <= 1e-6:
        raise ValueError("vacuum tool must start away from the payload")
    return [component / distance for component in offset], distance


def _hit_path(hit: object) -> str:
    if not isinstance(hit, dict) or hit.get("hit") is not True:
        return ""
    for key in ("collision", "rigidBody"):
        if value := str(hit.get(key) or ""):
            return value
    return ""


def _interpolate(start: list[float], end: list[float], step: int, total: int) -> list[float]:
    ratio = step / total
    return [start[index] + (end[index] - start[index]) * ratio for index in range(3)]


def _require_clear_transfer_path(
    *,
    raycast: Any,
    start: list[float],
    end: list[float],
    payload_dimensions: list[float],
    destination_path: str,
) -> None:
    direction, distance = _unit_offset(start, end)
    payload_clearance = max(payload_dimensions) / 2 + 0.002
    if payload_clearance >= distance:
        raise ValueError("vacuum transfer path is shorter than the payload clearance")
    ray_origin = [start[index] + direction[index] * payload_clearance for index in range(3)]
    hit = raycast(tuple(ray_origin), tuple(direction), distance - payload_clearance)
    blocker_path = _hit_path(hit)
    if blocker_path and not (
        blocker_path == destination_path or blocker_path.startswith(f"{destination_path}/")
    ):
        raise RuntimeError(f"vacuum transfer path is physically blocked by {blocker_path}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--request", type=Path, required=True)
    parser.add_argument("--events", type=Path, required=True)
    parser.add_argument("--headless", action="store_true")
    args, _unknown = parser.parse_known_args()
    writer = EventWriter(args.events)
    request = json.loads(args.request.read_text(encoding="utf-8"))
    command = parse_vacuum_transfer(request)
    scene = materialize_world_scene(args.request)
    scene_path = verified_input_path(
        args.request,
        request,
        name=PHYSICS_SCENE_INPUT,
        content_types=USD_CONTENT_TYPES,
    )
    validate_composition_closed_usda(scene_path)
    tool_entity = role_entity(scene, "vacuum_tool")
    payload_entity = role_entity(scene, "payload")
    destination_entity = role_entity(scene, "destination")
    tool_start = _position(tool_entity, label="vacuum tool")
    payload_belief = _position(payload_entity, label="payload belief")
    destination_position = _position(destination_entity, label="destination")
    tool_dimensions = _dimensions(tool_entity, label="vacuum tool")
    payload_dimensions = _dimensions(payload_entity, label="payload")
    destination_dimensions = _dimensions(destination_entity, label="destination")
    delivery_position = [
        destination_position[0],
        destination_position[1],
        destination_position[2] + destination_dimensions[2] / 2 + payload_dimensions[2] / 2,
    ]

    from isaacsim import SimulationApp

    simulation_app = SimulationApp({"headless": args.headless})
    exit_code = 0
    try:
        import isaacsim.core.experimental.utils.app as app_utils
        import numpy as np
        import omni.usd
        from isaacsim.core.experimental.objects import Cube
        from isaacsim.core.experimental.prims import GeomPrim, RigidPrim
        from isaacsim.core.simulation_manager import SimulationManager
        from isaacsim.core.version import get_version
        from pxr import Sdf, UsdPhysics

        context = omni.usd.get_context()
        root_layer = Sdf.Layer.FindOrOpen(str(scene_path))
        if root_layer is None or layer_asset_dependencies(root_layer):
            raise ValueError("vacuum transfer requires a dependency-free USDA stage")
        if not context.open_stage(str(scene_path)):
            raise RuntimeError("Isaac could not open the attested physics scene")
        app_utils.update_app(steps=30)
        stage = context.get_stage()
        payload_root = entity_root(stage, command.payload_entity_id)
        payload_prim = observation_prim(stage, payload_root)
        payload_path = str(payload_prim.GetPath())
        physical_start = _prim_position(stage, payload_prim)
        if math.dist(physical_start, payload_belief) > command.belief_tolerance_m:
            raise ValueError("corrected Lodge payload belief does not match the continued stage")

        destination_path = "/World/LodgeVacuumDestination"
        destination = Cube(
            paths=destination_path,
            positions=np.asarray(destination_position),
            sizes=1.0,
            scales=np.asarray(destination_dimensions),
            colors="green",
        )
        GeomPrim(paths=destination.paths, apply_collision_apis=True)
        tool = Cube(
            paths="/World/LodgeVacuumTool",
            positions=np.asarray(tool_start),
            sizes=1.0,
            scales=np.asarray(tool_dimensions),
            colors="orange",
        )
        GeomPrim(paths=tool.paths, apply_collision_apis=True)
        tool_rigid = RigidPrim(paths=tool.paths)
        tool_api = UsdPhysics.RigidBodyAPI.Apply(stage.GetPrimAtPath("/World/LodgeVacuumTool"))
        tool_api.CreateKinematicEnabledAttr(True)
        payload_api = UsdPhysics.RigidBodyAPI(payload_prim)
        if not payload_api:
            raise ValueError("vacuum payload observation prim is not a rigid body")
        payload_rigid = RigidPrim(paths=payload_path)

        SimulationManager.setup_simulation(dt=1.0 / 60.0, device="cpu")
        SimulationManager.get_physics_scenes()[0].set_enabled_gpu_dynamics(False)
        app_utils.play()
        for _ in range(command.articulation_settle_frames):
            simulation_app.update()
        physical_start, _physical_orientation = _rigid_pose(payload_rigid)
        if math.dist(physical_start, payload_belief) > command.belief_tolerance_m:
            raise ValueError("continued stage diverged from the corrected Lodge payload belief")

        approach_direction, approach_distance = _unit_offset(tool_start, physical_start)
        tool_clearance = math.sqrt(
            sum(component * component for component in tool_dimensions)
        ) / 2 + 0.002
        if tool_clearance >= approach_distance:
            raise ValueError("vacuum approach is shorter than the tool clearance")
        approach_origin = [
            tool_start[index] + approach_direction[index] * tool_clearance
            for index in range(3)
        ]
        hit = physx_raycast_closest()(
            tuple(approach_origin),
            tuple(approach_direction),
            approach_distance - tool_clearance + 1e-4,
        )
        blocker_path = _hit_path(hit)
        if blocker_path != payload_path and not blocker_path.startswith(f"{payload_path}/"):
            raise RuntimeError(
                f"vacuum approach is physically blocked by {blocker_path or 'empty space'}"
            )
        _require_clear_transfer_path(
            raycast=physx_raycast_closest(),
            start=physical_start,
            end=delivery_position,
            payload_dimensions=payload_dimensions,
            destination_path=destination_path,
        )
        contact_clearance = max(tool_dimensions) / 2
        contact_position = [
            physical_start[index] - approach_direction[index] * contact_clearance
            for index in range(3)
        ]
        writer.emit("progress", stage="approach", detail="Vacuum tool approaching payload")
        for frame in range(1, command.approach_frames + 1):
            tool_rigid.set_world_poses(
                positions=np.asarray(
                    _interpolate(tool_start, contact_position, frame, command.approach_frames)
                )
            )
            simulation_app.update()

        payload_api.CreateKinematicEnabledAttr(True)
        grasp_offset = [contact_position[index] - physical_start[index] for index in range(3)]
        writer.emit("progress", stage="transfer", detail="Vacuum grasp acquired")
        for frame in range(1, command.transfer_frames + 1):
            payload_position = _interpolate(
                physical_start, delivery_position, frame, command.transfer_frames
            )
            tool_position = [payload_position[index] + grasp_offset[index] for index in range(3)]
            payload_rigid.set_world_poses(positions=np.asarray(payload_position))
            tool_rigid.set_world_poses(positions=np.asarray(tool_position))
            simulation_app.update()
        pre_release_payload, _pre_release_orientation = _rigid_pose(payload_rigid)
        pre_release_error = math.dist(pre_release_payload, delivery_position)
        if pre_release_error > command.delivery_tolerance_m:
            raise RuntimeError(
                "vacuum grasp did not reach the delivery pose: "
                f"target={delivery_position}, actual={pre_release_payload}, "
                f"error_m={pre_release_error}"
            )
        payload_api.CreateKinematicEnabledAttr(False)
        payload_rigid.set_velocities(
            linear_velocities=np.zeros(3),
            angular_velocities=np.zeros(3),
        )
        for _ in range(command.release_settle_frames):
            simulation_app.update()
        final_position, final_orientation = _rigid_pose(payload_rigid)
        final_payload = _world_observation(
            stage,
            prim_path=payload_path,
            entity_id=command.payload_entity_id,
            frame_entity_id=str(scene["root_frame_entity_id"]),
            observer_entity_id=command.tool_entity_id,
            confidence=1.0,
        )
        final_payload["position_m"] = final_position
        final_payload["orientation_quaternion_xyzw"] = final_orientation
        final_error = math.dist(final_payload["position_m"], delivery_position)
        if final_error > command.delivery_tolerance_m:
            raise RuntimeError(
                "vacuum transfer did not deliver the payload within tolerance: "
                f"target={delivery_position}, actual={final_payload['position_m']}, "
                f"error_m={final_error}"
            )
        writer.emit("observation", observation=final_payload)
        writer.emit(
            "observation",
            observation=_world_observation(
                stage,
                prim_path="/World/LodgeVacuumTool",
                entity_id=command.tool_entity_id,
                frame_entity_id=str(scene["root_frame_entity_id"]),
            ),
        )
        app_utils.pause()
        output = export_continued_stage(stage, args.request.parent)
        writer.emit(
            "result",
            detail="Vacuum transfer completed",
            result={
                "controller": "KinematicVacuumContactTransfer",
                "tool_entity_id": command.tool_entity_id,
                "payload_entity_id": command.payload_entity_id,
                "destination_entity_id": command.destination_entity_id,
                "approach_raycast_hit": blocker_path,
                "approach_distance_m": approach_distance,
                "delivery_position_m": delivery_position,
                "pre_release_payload_position_m": pre_release_payload,
                "pre_release_error_m": pre_release_error,
                "final_payload_position_m": final_payload["position_m"],
                "final_delivery_error_m": final_error,
                "isaac_version": list(get_version()),
                "physics_device": "cpu",
                "gpu_dynamics": False,
                "physics_dt_seconds": 1.0 / 60.0,
                "output_artifacts": [output],
            },
        )
        app_utils.stop()
    except Exception as exc:
        exit_code = 1
        writer.emit("error", error=str(exc), traceback=traceback.format_exc())
        raise
    finally:
        simulation_app.close(exit_code=exit_code)


if __name__ == "__main__":
    main()
