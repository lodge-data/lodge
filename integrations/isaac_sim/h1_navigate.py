#!/usr/bin/env python3
"""Execute an ontology-authored H1 navigation task in a frozen Lodge world."""

from __future__ import annotations

import argparse
import json
import math
import traceback
from pathlib import Path
from typing import Any

try:
    from .evaluator_world import instantiate_physical_world
    from .franka_pick_place import EventWriter
    from .h1_learned_motion import (
        H1JointRobotAdapter,
        H1PolicyAdapter,
        JointPositionSafetyGate,
        PlanarGoalLimits,
    )
    from .h1_navigation_contract import parse_h1_navigation_spec
    from .h1_pose_alignment import pose_alignment
    from .h1_trajectory import append_trajectory_sample, robot_pose, trajectory_sample
    from .isaac_visual_nodes import IsaacVisualNodeReader
    from .joint_motion import first_row as _first_row
    from .motion_policy_evidence import (
        FileEvidenceSink,
        sha256_bytes,
        write_evidence_archive,
        write_json_artifact,
    )
    from .motion_policy_executor import MotionPolicyExecutor, PolicyArtifact
    from .planar_path_execution import PlanarPathExecution
    from .planar_path_planner import (
        body_bounds,
        obstacles_from_world_stage,
        plan_planar_path,
    )
    from .spatial_visual_evidence import (
        ArticulationEvidenceRecorder,
        spatial_outcome_payload,
    )
    from .world_scene import materialize_world_scene, role_entity
except ImportError:
    from evaluator_world import instantiate_physical_world
    from franka_pick_place import EventWriter
    from h1_learned_motion import (
        H1JointRobotAdapter,
        H1PolicyAdapter,
        JointPositionSafetyGate,
        PlanarGoalLimits,
    )
    from h1_navigation_contract import parse_h1_navigation_spec
    from h1_pose_alignment import pose_alignment
    from h1_trajectory import append_trajectory_sample, robot_pose, trajectory_sample
    from isaac_visual_nodes import IsaacVisualNodeReader
    from joint_motion import first_row as _first_row
    from motion_policy_evidence import (
        FileEvidenceSink,
        sha256_bytes,
        write_evidence_archive,
        write_json_artifact,
    )
    from motion_policy_executor import MotionPolicyExecutor, PolicyArtifact
    from planar_path_execution import PlanarPathExecution
    from planar_path_planner import (
        body_bounds,
        obstacles_from_world_stage,
        plan_planar_path,
    )
    from spatial_visual_evidence import ArticulationEvidenceRecorder, spatial_outcome_payload
    from world_scene import materialize_world_scene, role_entity

PROTOCOL_VERSION = "lodge.external-task.v1"
ROBOT_PRIM_PATH = "/World/H1"


def _frame(entity: dict[str, Any], *, label: str) -> tuple[list[float], list[float]]:
    frame = entity.get("frame")
    if not isinstance(frame, dict):
        raise ValueError(f"{label} entity has no resolved spatial frame")
    position = frame.get("position_m")
    orientation = frame.get("orientation_quaternion_xyzw")
    if not isinstance(position, list) or len(position) != 3:
        raise ValueError(f"{label} position must contain three coordinates")
    if not isinstance(orientation, list) or len(orientation) != 4:
        raise ValueError(f"{label} orientation must contain four coordinates")
    position_values = [float(component) for component in position]
    orientation_values = [float(component) for component in orientation]
    if not all(math.isfinite(component) for component in [*position_values, *orientation_values]):
        raise ValueError(f"{label} spatial frame must be finite")
    norm = math.sqrt(sum(component * component for component in orientation_values))
    if norm < 1e-9:
        raise ValueError(f"{label} orientation cannot be zero")
    return position_values, [component / norm for component in orientation_values]


def _joint_limits(robot: Any) -> tuple[list[float], list[float], list[float]]:
    lower, upper = robot.get_dof_limits()
    return (
        _first_row(lower, label="H1 lower joint limits"),
        _first_row(upper, label="H1 upper joint limits"),
        _first_row(robot.get_dof_max_velocities(), label="H1 maximum joint velocities"),
    )


def _omni_bytes(client: Any, path: str) -> bytes:
    result, _version, content = client.read_file(path)
    if result != client.Result.OK:
        raise ValueError(f"could not read policy artifact: {path} ({result})")
    return bytes(memoryview(content))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--request", type=Path, required=True)
    parser.add_argument("--events", type=Path, required=True)
    parser.add_argument("--headless", action="store_true")
    args, _unknown = parser.parse_known_args()
    writer = EventWriter(args.events)
    request = json.loads(args.request.read_text(encoding="utf-8"))
    if request.get("protocol_version") != PROTOCOL_VERSION:
        raise ValueError("unsupported Lodge external-task protocol")
    spec = parse_h1_navigation_spec(request)
    task_root = args.request.resolve().parent
    scene = materialize_world_scene(args.request)
    resource = role_entity(scene, spec.mobile_resource_role)
    destination = role_entity(scene, spec.destination_role)
    resource_position, resource_orientation_xyzw = _frame(resource, label="mobile resource")
    destination_position, destination_orientation_xyzw = _frame(destination, label="destination")
    spawn_position = [resource_position[index] + spec.spawn_offset_m[index] for index in range(3)]
    goal_position = [destination_position[index] + spec.goal_offset_m[index] for index in range(3)]
    spawn_orientation_wxyz = [
        resource_orientation_xyzw[3],
        *resource_orientation_xyzw[:3],
    ]
    goal_orientation_wxyz = [
        destination_orientation_xyzw[3],
        *destination_orientation_xyzw[:3],
    ]

    writer.emit("progress", stage="loading", detail="Loading Isaac Sim runtime")
    from isaacsim import SimulationApp

    simulation_app = SimulationApp({"headless": args.headless})
    writer.emit("progress", stage="loading", detail="Isaac Sim runtime loaded")
    exit_code = 0
    try:
        import omni.client
        import warp as wp
        from isaacsim.core.deprecation_manager import import_module
        from isaacsim.core.experimental.objects import DomeLight, GroundPlane
        from isaacsim.core.experimental.prims import RigidPrim
        from isaacsim.core.experimental.utils import app as app_utils
        from isaacsim.core.experimental.utils.stage import get_current_stage
        from isaacsim.core.simulation_manager import SimulationManager
        from isaacsim.core.simulation_manager.impl.isaac_events import IsaacEvents
        from isaacsim.core.version import get_version
        from isaacsim.robot.policy.examples.robots import H1FlatTerrainPolicy
        from isaacsim.storage.native import get_assets_root_path
        from pxr import UsdGeom, UsdPhysics

        torch = import_module("torch")
        SimulationManager.set_backend("torch")
        SimulationManager.set_physics_sim_device("cuda:0")
        GroundPlane("/World/ground_plane")
        DomeLight("/World/DomeLight").set_intensities(1000)
        controller = H1FlatTerrainPolicy(
            prim_path=ROBOT_PRIM_PATH,
            position=spawn_position,
            orientation=spawn_orientation_wxyz,
        )
        stage = get_current_stage()
        excluded_entity_ids = {resource["id"], destination["id"]}
        world_stage = instantiate_physical_world(
            stage,
            scene,
            request_path=args.request,
            excluded_entity_ids=excluded_entity_ids,
            app_utils=app_utils,
            simulation_app=simulation_app,
        )
        SimulationManager.setup_simulation(dt=float(controller._dt), device="cuda:0")
        app_utils.update_app(steps=10)
        app_utils.play()
        app_utils.update_app(steps=2)
        controller.initialize()
        controller.post_reset()
        visual_recorder = None
        resource_geometry = resource.get("geometry")
        if isinstance(resource_geometry, dict) and resource_geometry.get("kind") == "glb":
            visual_reader = IsaacVisualNodeReader(
                stage=stage,
                usd_geom=UsdGeom,
                usd_physics=UsdPhysics,
                root_prim_path=ROBOT_PRIM_PATH,
                visual_node_paths=resource_geometry["visual_node_paths"],
                rigid_prim_type=RigidPrim,
                read_root_pose=lambda: robot_pose(controller.robot),
            )
            visual_recorder = ArticulationEvidenceRecorder(
                entity_id=resource["id"],
                node_paths=visual_reader.node_paths,
                read_pose=visual_reader.read_pose,
            )
        start_position, start_orientation_xyzw = robot_pose(controller.robot)
        position_offset_m, orientation_alignment_xyzw = pose_alignment(
            start_position,
            start_orientation_xyzw,
            resource_position,
            resource_orientation_xyzw,
        )
        path_clearance, body_vertical_interval = body_bounds(
            resource,
            spawn_position_m=start_position,
            additional_clearance_m=spec.additional_path_clearance_m,
        )
        path_obstacles = obstacles_from_world_stage(
            scene,
            world_stage,
            excluded_entity_ids=excluded_entity_ids,
        )

        def create_path(start_xy_m: Any):
            return plan_planar_path(
                start_xy_m=start_xy_m,
                goal_xy_m=goal_position[:2],
                obstacles=path_obstacles,
                clearance_m=path_clearance,
                body_vertical_interval_m=body_vertical_interval,
            )

        navigation = PlanarPathExecution(
            initial_path=create_path(start_position[:2]),
            planner=create_path,
            waypoint_tolerance_m=spec.position_tolerance_m,
            minimum_progress_m=spec.minimum_progress_m,
            stalled_observation_limit=spec.stalled_observation_limit,
            maximum_replans=spec.maximum_replans,
        )
        lower_limits, upper_limits, maximum_velocities = _joint_limits(controller.robot)

        assets_root = get_assets_root_path()
        if not assets_root:
            raise ValueError("Isaac assets root is unavailable")
        policy_path = f"{assets_root}/Isaac/Samples/Policies/h1/physx_policy.pt"
        configuration_path = f"{assets_root}/Isaac/Samples/Policies/h1/physx_env.yaml"
        artifact = PolicyArtifact(
            name="nvidia-h1-flat-terrain",
            version="isaac-sim-6.0.1-physx",
            checkpoint_sha256=sha256_bytes(_omni_bytes(omni.client, policy_path)),
            configuration_sha256=sha256_bytes(_omni_bytes(omni.client, configuration_path)),
        )
        evidence_root = task_root / "learned-motion-evidence"
        if evidence_root.exists():
            raise ValueError("learned-motion evidence directory already exists")
        evidence = FileEvidenceSink(evidence_root)
        executor = MotionPolicyExecutor(
            operation_run_id=str(request["operation_run_id"]),
            world_snapshot_id=str(scene["world_snapshot"]["id"]),
            world_snapshot_sha256=str(scene["world_snapshot"]["sha256"]),
            policy_artifact=artifact,
            robot=H1JointRobotAdapter(controller, torch=torch, warp=wp),
            policy=H1PolicyAdapter(
                controller,
                torch=torch,
                limits=PlanarGoalLimits(
                    position_tolerance_m=spec.position_tolerance_m,
                    linear_gain_per_second=1.0,
                    angular_gain_per_second=2.0,
                    maximum_forward_velocity_mps=0.6,
                    maximum_lateral_velocity_mps=0.3,
                    maximum_yaw_velocity_rps=0.8,
                ),
            ),
            safety_gate=JointPositionSafetyGate(
                joint_names=controller.robot.dof_names,
                lower_limits=lower_limits,
                upper_limits=upper_limits,
                maximum_velocities=maximum_velocities,
                measured_position_tolerances=[0.01] * len(controller.robot.dof_names),
                maximum_target_limit_overshoots=[2.0] * len(controller.robot.dof_names),
            ),
            evidence_sink=evidence,
        )
        writer.emit("progress", stage="physics", detail="H1 learned navigation started")
        trajectory_samples = [
            trajectory_sample(
                controller.robot,
                offset_seconds=0.0,
                position_offset_m=position_offset_m,
                support_plane_z_m=resource_position[2],
                orientation_alignment_xyzw=orientation_alignment_xyzw,
            )
        ]
        if visual_recorder:
            visual_recorder.append(0.0)
        decimation = int(controller._decimation)
        physics_frame = 0
        simulation_time_s = 0.0
        callback_error: list[Exception] = []

        def execute_after_physics_step(step_size: float, _context: Any) -> None:
            nonlocal physics_frame, simulation_time_s
            if physics_frame >= spec.maximum_physics_steps or callback_error:
                return
            try:
                if physics_frame % decimation == 0:
                    target_xy = navigation.current_target_xy_m
                    executor.step(
                        phase="navigate_to_spatial_goal",
                        goal_position_m=[target_xy[0], target_xy[1], goal_position[2]],
                        goal_orientation_wxyz=goal_orientation_wxyz,
                        monotonic_time_s=simulation_time_s,
                    )
                physics_frame += 1
                simulation_time_s += step_size
            except Exception as error:
                callback_error.append(error)

        callback_id = SimulationManager.register_callback(
            execute_after_physics_step,
            IsaacEvents.POST_PHYSICS_STEP,
        )
        reached_goal = False
        try:
            while physics_frame < spec.maximum_physics_steps and not callback_error:
                simulation_app.update()
                if physics_frame and physics_frame % spec.observation_interval_steps == 0:
                    position = _first_row(
                        controller.robot.get_world_poses()[0], label="H1 runtime pose"
                    )
                    append_trajectory_sample(
                        trajectory_samples,
                        trajectory_sample(
                            controller.robot,
                            offset_seconds=simulation_time_s,
                            position_offset_m=position_offset_m,
                            support_plane_z_m=resource_position[2],
                            orientation_alignment_xyzw=orientation_alignment_xyzw,
                        ),
                    )
                    if visual_recorder:
                        visual_recorder.append(simulation_time_s)
                    progress = navigation.observe(position[:2])
                    if progress["replanned"]:
                        writer.emit(
                            "progress",
                            stage="planning",
                            detail=(
                                f"H1 path replanned from measured pose ({navigation.replan_count})"
                            ),
                        )
                    if progress["reached_goal"]:
                        reached_goal = True
                        break
                if physics_frame and physics_frame % 200 == 0:
                    writer.emit(
                        "progress",
                        stage="physics",
                        detail=f"H1 learned navigation frame {physics_frame}",
                    )
        finally:
            SimulationManager.deregister_callback(callback_id)
        if callback_error:
            raise callback_error[0]
        app_utils.pause()
        final_position = _first_row(controller.robot.get_world_poses()[0], label="final pose")
        final_error = math.dist(final_position[:2], goal_position[:2])
        if final_position[2] - resource_position[2] < spec.minimum_upright_clearance_m:
            raise RuntimeError("H1 fell below the configured upright-height bound")
        if not reached_goal and final_error > spec.position_tolerance_m:
            raise RuntimeError(
                f"H1 did not reach the spatial goal within {spec.maximum_physics_steps} steps; "
                f"final planar error was {final_error:.6f} m"
            )
        append_trajectory_sample(
            trajectory_samples,
            trajectory_sample(
                controller.robot,
                offset_seconds=simulation_time_s,
                position_offset_m=position_offset_m,
                support_plane_z_m=resource_position[2],
                orientation_alignment_xyzw=orientation_alignment_xyzw,
            ),
        )
        if visual_recorder:
            visual_recorder.append(simulation_time_s)
        navigation_evidence = navigation.as_payload()
        result = {
            "controller": "H1FlatTerrainPolicy",
            "isaac_version": list(get_version()),
            "physics_device": "cuda:0",
            "physics_dt_seconds": float(controller._dt),
            "physics_steps": physics_frame,
            "simulation_time_s": simulation_time_s,
            "operation_run_id": str(request["operation_run_id"]),
            "world_snapshot": dict(scene["world_snapshot"]),
            "mobile_resource_entity_id": resource["id"],
            "destination_entity_id": destination["id"],
            "start_position_m": start_position,
            "goal_position_m": goal_position,
            "final_position_m": final_position,
            "final_planar_error_m": final_error,
            "position_tolerance_m": spec.position_tolerance_m,
            "execution_metrics": {
                "goal_error_m": final_error,
                "duration_seconds": simulation_time_s,
            },
            "navigation": navigation_evidence,
            "spatial_outcome": spatial_outcome_payload(
                frame_entity_id=scene["root_frame_entity_id"],
                duration_seconds=simulation_time_s,
                trajectories=[{"entity_id": resource["id"], "samples": trajectory_samples}],
                articulations=(
                    [visual_recorder.as_payload(duration_seconds=simulation_time_s)]
                    if visual_recorder
                    else None
                ),
            ),
            "inference_count": len(evidence.records),
            "evidence_manifest_sha256": evidence.manifest_sha256(),
            "policy": artifact.as_payload(),
            "world_scene": {
                "root_prim_path": world_stage["root_prim_path"],
                "site_model_prim_path": world_stage["site_model_prim_path"],
                "site_model_source_sha256": world_stage["site_model_source_sha256"],
                "instantiated_entity_count": len(world_stage["instantiated_entities"]),
                "skipped_entity_count": len(world_stage["skipped_entities"]),
                "static_collider_count": world_stage["static_collider_count"],
                "evaluator_world": world_stage["evaluator_world"],
            },
            "headless": args.headless,
        }
        spatial_outcome = result.pop("spatial_outcome")
        result["spatial_outcome_artifact"] = "spatial-outcome.json"
        outputs = [
            write_json_artifact(task_root, "task-report.json", result),
            write_json_artifact(
                task_root,
                "navigation-plan-evidence.json",
                navigation_evidence,
            ),
            write_evidence_archive(
                evidence_root,
                task_root / "outputs" / "learned-motion-evidence.tar",
            ),
            write_json_artifact(task_root, "spatial-outcome.json", spatial_outcome),
        ]
        result["output_artifacts"] = outputs
        writer.emit("result", detail="H1 learned navigation completed", result=result)
        app_utils.stop()
    except Exception as exc:
        exit_code = 1
        writer.emit("error", error=str(exc), traceback=traceback.format_exc())
        raise
    finally:
        simulation_app.close(exit_code=exit_code)


if __name__ == "__main__":
    main()
