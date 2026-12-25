#!/usr/bin/env python3
"""Run one Lodge-authored Franka pick/place task in Isaac Sim 6.x."""

from __future__ import annotations

import argparse
import hashlib
import importlib
import json
import math
import sys
import traceback
from pathlib import Path
from typing import Any

try:
    from .belief_driven_pick import BeliefPoseView, PoseEvidence, pre_action_perception_config
    from .evaluator_world import evaluator_entity_override, instantiate_physical_world
    from .line_of_sight_sensor import physx_raycast_closest
    from .observer_runtime import ObserverFleetRuntime
    from .runtime_events import EventWriter
    from .sensor_identity import IdentityCandidateSet, apply_identity_model
    from .sensor_measurement import MeasurementDecision, apply_position_noise
    from .world_observation import (
        normalized_quaternion_xyzw as _normalized_quaternion_xyzw,  # noqa: F401
    )
    from .world_observation import world_observation as _world_observation
    from .world_scene import materialize_world_scene, role_entity
except ImportError:
    from belief_driven_pick import BeliefPoseView, PoseEvidence, pre_action_perception_config
    from evaluator_world import evaluator_entity_override, instantiate_physical_world
    from line_of_sight_sensor import physx_raycast_closest
    from observer_runtime import ObserverFleetRuntime
    from runtime_events import EventWriter
    from sensor_identity import IdentityCandidateSet, apply_identity_model
    from sensor_measurement import MeasurementDecision, apply_position_noise
    from world_observation import (  # noqa: F401
        normalized_quaternion_xyzw as _normalized_quaternion_xyzw,
    )
    from world_observation import world_observation as _world_observation
    from world_scene import materialize_world_scene, role_entity


def _position(value: object, *, label: str) -> list[float]:
    if not isinstance(value, list) or len(value) != 3:
        raise ValueError(f"{label} must contain three coordinates")
    coordinates = [float(component) for component in value]
    if not (-0.8 <= coordinates[0] <= 0.8 and -0.8 <= coordinates[1] <= 0.8):
        raise ValueError(f"{label} is outside the Franka workcell")
    if not 0 <= coordinates[2] <= 0.6:
        raise ValueError(f"{label} height is outside the Franka workcell")
    return coordinates


def _box_dimensions(entity: object, *, label: str) -> list[float]:
    if not isinstance(entity, dict):
        raise ValueError(f"{label} entity must be an object")
    geometry = entity.get("geometry")
    if not isinstance(geometry, dict) or geometry.get("kind") != "box":
        raise ValueError(f"{label} requires governed box geometry")
    value = geometry.get("dimensions_m")
    if not isinstance(value, list) or len(value) != 3:
        raise ValueError(f"{label} geometry must contain three dimensions")
    dimensions = [float(component) for component in value]
    if not all(math.isfinite(component) and component > 0 for component in dimensions):
        raise ValueError(f"{label} geometry dimensions must be finite and positive")
    return dimensions


def _scene_position(entity: dict[str, Any], *, label: str) -> list[float]:
    frame = entity.get("frame")
    if not isinstance(frame, dict):
        raise ValueError(f"{label} entity has no world frame")
    return _position(frame.get("position_m"), label=label)


def _compensated_target_position(
    desired_item_position: list[float],
    end_effector_position: list[float],
    item_position: list[float],
) -> tuple[list[float], list[float]]:
    grasp_offset = [end_effector_position[index] - item_position[index] for index in range(3)]
    return (
        [desired_item_position[index] + grasp_offset[index] for index in range(3)],
        grasp_offset,
    )


def _enable_required_extension(app_utils: Any, name: str) -> None:
    enabled = app_utils.enable_extension(name)

    import omni.kit.app

    manager = omni.kit.app.get_app().get_extension_manager()
    extension_path = manager.get_extension_path_by_module(name)
    if enabled and extension_path:
        sys.path.insert(0, extension_path)
        import isaacsim
        import isaacsim.robot
        import isaacsim.robot.experimental

        isaacsim_root = str(Path(extension_path) / "isaacsim")
        robot_root = str(Path(isaacsim_root) / "robot")
        experimental_root = str(Path(robot_root) / "experimental")
        if isaacsim_root not in isaacsim.__path__:
            isaacsim.__path__.append(isaacsim_root)
        if robot_root not in isaacsim.robot.__path__:
            isaacsim.robot.__path__.append(robot_root)
        if experimental_root not in isaacsim.robot.experimental.__path__:
            isaacsim.robot.experimental.__path__.append(experimental_root)
        for module_name in tuple(sys.modules):
            if module_name == name or module_name.startswith(f"{name}."):
                sys.modules.pop(module_name, None)
        importlib.invalidate_caches()
        try:
            importlib.import_module("isaacsim.robot.experimental.manipulators")
            importlib.import_module(name)
            return
        except ModuleNotFoundError as exc:
            import_error = str(exc)
    else:
        import_error = "extension manager returned no module path"
    discovered = sorted(
        str(extension.get("id"))
        for extension in manager.get_extensions()
        if name in {str(extension.get("id", "")).rsplit("-", 1)[0], extension.get("name")}
        or name in str(extension.get("id", ""))
    )
    raise RuntimeError(
        f"required Isaac extension {name!r} could not be imported; "
        f"extension_path={extension_path!r}; import_error={import_error!r}; "
        f"discovered={discovered}"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--request", type=Path, required=True)
    parser.add_argument("--events", type=Path, required=True)
    parser.add_argument("--headless", action="store_true")
    args, _unknown = parser.parse_known_args()
    writer = EventWriter(args.events)
    request = json.loads(args.request.read_text(encoding="utf-8"))
    if request.get("protocol_version") != "lodge.external-task.v1":
        raise ValueError("unsupported Lodge external-task protocol")
    if request.get("task_type") != "isaac.franka.pick_place.v1":
        raise ValueError("Franka runner received an unsupported task type")
    scene = materialize_world_scene(args.request)
    observer_fleet = ObserverFleetRuntime.prepare(request, scene)
    pre_action_config = pre_action_perception_config(request, scene)
    entities = {
        "resource": role_entity(scene, "manipulator"),
        "item": role_entity(scene, "payload"),
        "destination": role_entity(scene, "destination"),
        "root": {"entity_id": scene["root_frame_entity_id"]},
    }
    item_position = _scene_position(entities["item"], label="item position")
    item_override = evaluator_entity_override(scene, entities["item"]["id"])
    physical_item_position = (
        _position(list(item_override["position_m"]), label="physical item position")
        if item_override is not None
        else item_position
    )
    destination_position = _scene_position(entities["destination"], label="destination position")
    item_size = _box_dimensions(entities["item"], label="item")
    destination_size = _box_dimensions(entities["destination"], label="destination")
    parameters = request.get("parameters") or {}
    emit_payload_state = parameters.get("emit_payload_state_observations", True)
    if not isinstance(emit_payload_state, bool):
        raise ValueError("emit_payload_state_observations must be a boolean")
    controller_observations = (
        (("/World/robot", "resource"), ("/World/Cube", "item"))
        if emit_payload_state
        else (("/World/robot", "resource"),)
    )
    place_offset = _position(
        list(parameters.get("place_offset_m", [0.0, 0.0, 0.08])),
        label="place offset",
    )
    target_position = [destination_position[index] + place_offset[index] for index in range(3)]
    target_position = _position(target_position, label="offset destination position")

    from isaacsim import SimulationApp

    simulation_app = SimulationApp({"headless": args.headless})
    try:
        import isaacsim.core.experimental.utils.app as app_utils
        import numpy as np
        from isaacsim.core.experimental.objects import Cube, DomeLight, GroundPlane
        from isaacsim.core.experimental.prims import GeomPrim
        from isaacsim.core.experimental.utils.stage import get_current_stage
        from isaacsim.core.simulation_manager import SimulationManager
        from isaacsim.core.version import get_version

        _enable_required_extension(
            app_utils,
            "isaacsim.robot.experimental.manipulators.examples",
        )
        from isaacsim.robot.experimental.manipulators.examples.franka import FrankaPickPlace

        GroundPlane("/World/ground_plane")
        dome_light = DomeLight("/World/DomeLight")
        dome_light.set_intensities(1000)
        destination = Cube(
            paths="/World/Destination",
            positions=np.asarray(destination_position),
            sizes=1.0,
            scales=np.asarray(destination_size),
            colors="green",
        )
        GeomPrim(paths=destination.paths, apply_collision_apis=True)
        controller = FrankaPickPlace()
        controller.setup_scene(
            cube_initial_position=np.asarray(physical_item_position),
            cube_size=np.asarray(item_size),
            target_position=np.asarray(target_position),
        )
        stage = get_current_stage()
        world_stage = instantiate_physical_world(
            stage,
            scene,
            request_path=args.request,
            excluded_entity_ids={
                entity_id for members in scene["roles"].values() for entity_id in members
            },
            app_utils=app_utils,
            simulation_app=simulation_app,
        )
        observer_fleet.stage(stage, scene)
        visibility_raycast = physx_raycast_closest() if observer_fleet else None
        SimulationManager.setup_simulation(dt=1.0 / 60.0, device="cpu")
        physics_scene = SimulationManager.get_physics_scenes()[0]
        physics_scene.set_enabled_gpu_dynamics(False)
        app_utils.play()
        app_utils.update_app(steps=20)
        max_steps = int(parameters.get("max_steps", sum(controller.events_dt) + 120))
        if not 60 <= max_steps <= 10_000:
            raise ValueError("max_steps must be between 60 and 10000")
        perception_frames = pre_action_config.frames if pre_action_config else 0
        observer_fleet.validate_frame_budget(perception_frames or max_steps)
        step_count = 0
        transfer_start_step = int(sum(controller.events_dt[:4]))
        grasp_offset: list[float] | None = None
        physical_cube = controller.cube
        pose_evidence = PoseEvidence(entities["item"]["id"])

        def emit_environment(
            entity_id: str,
            prim_path: str,
            observer_entity_id: str,
            confidence: float,
            decision: MeasurementDecision,
            candidate_set: IdentityCandidateSet | None,
        ) -> None:
            observation = _world_observation(
                stage,
                prim_path=prim_path,
                entity_id=entity_id,
                frame_entity_id=entities["root"]["entity_id"],
                observer_entity_id=observer_entity_id,
                confidence=confidence,
            )
            apply_position_noise(observation, decision.position_noise_m)
            apply_identity_model(observation, candidate_set)
            pose_evidence.retain(observation)
            writer.emit(
                "observation",
                observation=observation,
            )

        if pre_action_config:
            if not visibility_raycast:
                raise ValueError("pre-action perception requires a configured observer")
            writer.emit("progress", stage="perception", detail="Pre-action sensing started")
            for perception_frame in range(1, perception_frames + 1):
                simulation_app.update()
                observer_fleet.advance(perception_frame)
                observer_fleet.sample(
                    perception_frame,
                    stage=stage,
                    scene=scene,
                    world_stage=world_stage,
                    additional_targets=(
                        {
                            "entity_id": entities["item"]["id"],
                            "prim_path": "/World/Cube",
                        },
                    ),
                    raycast_closest=visibility_raycast,
                    emit_environment=emit_environment,
                )
            observer_fleet.validate_complete(perception_frames)
        selected_pose = pose_evidence.selected()
        planned_item_position = (
            [float(value) for value in selected_pose["position_m"]]
            if selected_pose is not None
            else item_position
        )
        controller.reset()
        belief_pose = BeliefPoseView(physical_cube, planned_item_position, np)
        if pre_action_config:
            controller.cube = belief_pose
        writer.emit("progress", stage="physics", detail="Franka controller started")

        while simulation_app.is_running() and not controller.is_done():
            simulation_app.update()
            if step_count == transfer_start_step:
                belief_pose.use_physical_pose()
                item_pose = physical_cube.get_world_poses()[0].numpy()[0].tolist()
                end_effector_pose = controller.robot.get_current_state()[1][0].tolist()
                compensated_target, grasp_offset = _compensated_target_position(
                    target_position,
                    end_effector_pose,
                    item_pose,
                )
                controller.target_position = np.asarray(compensated_target)
                writer.emit(
                    "progress",
                    stage="grasp_calibration",
                    detail="Measured the payload transform for placement compensation",
                )
            controller.forward()
            step_count += 1
            runtime_frame = perception_frames + step_count
            observer_fleet.advance(runtime_frame)
            if visibility_raycast and pre_action_config is None:
                observer_fleet.sample(
                    runtime_frame,
                    stage=stage,
                    scene=scene,
                    world_stage=world_stage,
                    additional_targets=(
                        {
                            "entity_id": entities["item"]["id"],
                            "prim_path": "/World/Cube",
                        },
                    ),
                    raycast_closest=visibility_raycast,
                    emit_environment=emit_environment,
                )
            if step_count % 10 == 0:
                for prim_path, role in controller_observations:
                    writer.emit(
                        "observation",
                        observation=_world_observation(
                            stage,
                            prim_path=prim_path,
                            entity_id=entities[role]["id"],
                            frame_entity_id=entities["root"]["entity_id"],
                        ),
                    )
                for observer_motion in observer_fleet.moving_observers_due(runtime_frame):
                    writer.emit(
                        "observation",
                        observation=_world_observation(
                            stage,
                            prim_path=observer_motion.prim_path,
                            entity_id=observer_motion.entity_id,
                            frame_entity_id=entities["root"]["entity_id"],
                        ),
                    )
            if step_count % 60 == 0:
                writer.emit(
                    "progress",
                    stage="physics",
                    detail=f"Franka pick/place frame {step_count}",
                )
            if step_count >= max_steps:
                raise RuntimeError(f"Franka task exceeded its {max_steps}-frame budget")
        if not controller.is_done():
            raise RuntimeError("Isaac Sim stopped before the Franka task completed")
        for prim_path, role in controller_observations:
            writer.emit(
                "observation",
                observation=_world_observation(
                    stage,
                    prim_path=prim_path,
                    entity_id=entities[role]["id"],
                    frame_entity_id=entities["root"]["entity_id"],
                ),
            )
        observer_fleet.validate_complete(step_count)
        for observer_motion in observer_fleet.moving_observers_due(step_count, force=True):
            writer.emit(
                "observation",
                observation=_world_observation(
                    stage,
                    prim_path=observer_motion.prim_path,
                    entity_id=observer_motion.entity_id,
                    frame_entity_id=entities["root"]["entity_id"],
                ),
            )
        controller_result = {
            "controller": "FrankaPickPlace",
            "isaac_version": list(get_version()),
            "physics_device": "cpu",
            "gpu_dynamics": False,
            "physics_dt_seconds": 1.0 / 60.0,
            "frames": step_count,
            "headless": args.headless,
            "payload_state_observations": emit_payload_state,
            "grasp_offset_m": grasp_offset,
            "world_scene": world_stage,
            "line_of_sight_sensor": observer_fleet.report(),
            "pre_action_perception": (
                {
                    "configured": True,
                    "evidence_count": len(pose_evidence.rows),
                    "planned_item_position_m": planned_item_position,
                    "plan_changed_from_belief": planned_item_position != item_position,
                    "selected_observer_entity_id": (
                        selected_pose.get("observer_entity_id") if selected_pose else None
                    ),
                    "target_entity_id": pre_action_config.target_entity_id,
                }
                if pre_action_config
                else None
            ),
        }
        report = json.dumps(controller_result, separators=(",", ":"), sort_keys=True).encode(
            "utf-8"
        )
        output_dir = Path.cwd() / "outputs"
        output_dir.mkdir(mode=0o700, exist_ok=True)
        (output_dir / "task-report.json").write_bytes(report)
        controller_result["output_artifacts"] = [
            {
                "name": "task-report.json",
                "path": "outputs/task-report.json",
                "filename": "task-report.json",
                "content_type": "application/json",
                "size_bytes": len(report),
                "sha256": hashlib.sha256(report).hexdigest(),
            }
        ]
        writer.emit(
            "result",
            detail="Franka pick/place completed",
            result=controller_result,
        )
        app_utils.stop()
    except Exception as exc:
        writer.emit("error", error=str(exc), traceback=traceback.format_exc())
        raise
    finally:
        simulation_app.close()


if __name__ == "__main__":
    main()
