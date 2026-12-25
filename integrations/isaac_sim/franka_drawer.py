#!/usr/bin/env python3
"""Execute governed Franka drawer motion in a frozen Lodge world."""

from __future__ import annotations

import argparse
import json
import traceback
from pathlib import Path
from typing import Any

try:
    from . import franka_drawer_runtime as drawer_runtime
    from .entity_geometry import entity_orientation_wxyz, entity_position
    from .evaluator_world import instantiate_physical_world
    from .franka_drawer_comparison import (
        build_franka_drawer_comparison_manifest,
        comparison_control_from_manifest,
    )
    from .franka_drawer_contract import (
        opening_satisfies_goal,
        parse_franka_drawer_spec,
    )
    from .franka_learned_motion import (
        FrankaDrawerPolicyAdapter,
        FrankaJointRobotAdapter,
    )
    from .franka_pick_place import EventWriter
    from .joint_motion import first_row
    from .motion_policy_evidence import (
        FileEvidenceSink,
        sha256_bytes,
        write_evidence_archive,
        write_json_artifact,
    )
    from .motion_policy_executor import MotionPolicyExecutor, PolicyArtifact
    from .recorded_motion_policy import (
        RECORDED_MOTION_CONTENT_TYPES,
        RECORDED_MOTION_INPUT,
        RecordedMotionPolicy,
    )
    from .task_input_artifacts import verified_input_path
    from .world_scene import materialize_world_scene, role_entity
except ImportError:
    import franka_drawer_runtime as drawer_runtime
    from entity_geometry import entity_orientation_wxyz, entity_position
    from evaluator_world import instantiate_physical_world
    from franka_drawer_comparison import (
        build_franka_drawer_comparison_manifest,
        comparison_control_from_manifest,
    )
    from franka_drawer_contract import (
        opening_satisfies_goal,
        parse_franka_drawer_spec,
    )
    from franka_learned_motion import FrankaDrawerPolicyAdapter, FrankaJointRobotAdapter
    from franka_pick_place import EventWriter
    from joint_motion import first_row
    from motion_policy_evidence import (
        FileEvidenceSink,
        sha256_bytes,
        write_evidence_archive,
        write_json_artifact,
    )
    from motion_policy_executor import MotionPolicyExecutor, PolicyArtifact
    from recorded_motion_policy import (
        RECORDED_MOTION_CONTENT_TYPES,
        RECORDED_MOTION_INPUT,
        RecordedMotionPolicy,
    )
    from task_input_artifacts import verified_input_path
    from world_scene import materialize_world_scene, role_entity

PROTOCOL_VERSION = "lodge.external-task.v1"
ROBOT_PRIM_PATH = "/World/Franka"
CABINET_PRIM_PATH = "/World/Cabinet"
GPU_PHYSICS_DT_SECONDS = 1.0 / 400.0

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
    spec = parse_franka_drawer_spec(request)
    task_root = args.request.resolve().parent
    scene = materialize_world_scene(args.request)
    manipulator = role_entity(scene, spec.manipulator_role)
    cabinet_entity = role_entity(scene, spec.cabinet_role)
    drawer_entity = role_entity(scene, spec.drawer_role)
    target_entity = role_entity(scene, spec.target_role)
    robot_position = entity_position(manipulator, label="manipulator")
    robot_orientation = entity_orientation_wxyz(manipulator, label="manipulator")
    cabinet_position = entity_position(cabinet_entity, label="cabinet")
    cabinet_orientation = entity_orientation_wxyz(cabinet_entity, label="cabinet")
    drawer_position = entity_position(drawer_entity, label="drawer")
    drawer_orientation_wxyz = entity_orientation_wxyz(drawer_entity, label="drawer")
    target_position = entity_position(target_entity, label="drawer target")
    target_orientation_wxyz = entity_orientation_wxyz(target_entity, label="drawer target")
    drawer_runtime.require_supported_layout(
        robot_position,
        robot_orientation,
        cabinet_position,
        cabinet_orientation,
    )
    requested_opening = drawer_runtime.requested_opening(drawer_position, target_position)
    drawer_orientation_xyzw = [*drawer_orientation_wxyz[1:], drawer_orientation_wxyz[0]]

    from isaacsim import SimulationApp

    simulation_app = SimulationApp({"headless": args.headless})
    exit_code = 0
    try:
        import omni.client
        import omni.usd
        import warp as wp
        from isaacsim.core.deprecation_manager import import_module
        from isaacsim.core.experimental.objects import DomeLight, GroundPlane
        from isaacsim.core.experimental.prims import Articulation
        from isaacsim.core.experimental.utils import app as app_utils
        from isaacsim.core.experimental.utils.stage import (
            add_reference_to_stage,
            get_current_stage,
        )
        from isaacsim.core.simulation_manager import SimulationManager
        from isaacsim.core.simulation_manager.impl.isaac_events import IsaacEvents
        from isaacsim.core.version import get_version
        from isaacsim.robot.policy.examples.robots import FrankaOpenDrawerPolicy
        from isaacsim.storage.native import get_assets_root_path

        torch = import_module("torch")
        SimulationManager.set_backend("torch")
        SimulationManager.set_physics_sim_device("cuda:0")
        assets_root = get_assets_root_path()
        if not assets_root:
            raise ValueError("Isaac assets root is unavailable")
        cabinet_path = f"{assets_root}/Isaac/Props/Sektion_Cabinet/sektion_cabinet_instanceable.usd"
        policy_root = f"{assets_root}/Isaac/Samples/Policies/Franka_Policies/Open_Drawer_Policy"
        policy_path = f"{policy_root}/policy.pt"
        configuration_path = f"{policy_root}/env.yaml"
        GroundPlane("/World/ground_plane")
        DomeLight("/World/DomeLight").set_intensities(1000)
        add_reference_to_stage(cabinet_path, CABINET_PRIM_PATH)
        cabinet = Articulation(
            CABINET_PRIM_PATH,
            positions=cabinet_position,
            orientations=[0.0, 0.0, 0.0, 1.0],
        )
        controller = FrankaOpenDrawerPolicy(
            prim_path=ROBOT_PRIM_PATH,
            position=robot_position,
            cabinet=cabinet,
        )
        stage = get_current_stage()
        excluded_entity_ids = {
            manipulator["id"],
            cabinet_entity["id"],
            drawer_entity["id"],
            target_entity["id"],
        }
        world_stage = instantiate_physical_world(
            stage,
            scene,
            request_path=args.request,
            excluded_entity_ids=excluded_entity_ids,
            app_utils=app_utils,
            simulation_app=simulation_app,
        )
        while omni.usd.get_context().get_stage_loading_status()[2] > 0:
            simulation_app.update()
        SimulationManager.setup_simulation(dt=GPU_PHYSICS_DT_SECONDS, device="cuda:0")
        app_utils.update_app(steps=10)
        app_utils.play()
        app_utils.update_app(steps=2)
        controller.initialize()
        controller.post_reset()
        controller.robot.set_dof_positions(controller.default_pos.cpu().numpy().tolist())
        app_utils.update_app(steps=2)

        robot_adapter = FrankaJointRobotAdapter(controller, torch=torch, warp=wp)
        _initial_joint_names, initial_joint_positions, _initial_joint_velocities = (
            robot_adapter.read_joint_state()
        )
        lower_raw, upper_raw = controller.robot.get_dof_limits()
        lower_limits = first_row(lower_raw, label="Franka lower joint limits")
        upper_limits = first_row(upper_raw, label="Franka upper joint limits")
        maximum_velocities = first_row(
            controller.robot.get_dof_max_velocities(),
            label="Franka maximum joint velocities",
        )
        if spec.motion_source == "learned":
            policy_adapter: Any = FrankaDrawerPolicyAdapter(
                controller,
                lower_limits=lower_limits[:8],
                upper_limits=upper_limits[:8],
            )
            artifact = PolicyArtifact(
                name="nvidia-franka-open-drawer",
                version="isaac-sim-6.0.1-native-action-v1",
                checkpoint_sha256=sha256_bytes(drawer_runtime.omni_bytes(omni.client, policy_path)),
                configuration_sha256=sha256_bytes(
                    drawer_runtime.omni_bytes(omni.client, configuration_path)
                ),
            )
        else:
            recorded_path = verified_input_path(
                args.request,
                request,
                name=RECORDED_MOTION_INPUT,
                content_types=RECORDED_MOTION_CONTENT_TYPES,
            )
            policy_adapter = RecordedMotionPolicy.from_path(recorded_path)
            artifact = PolicyArtifact(
                name="recorded-joint-motion",
                version="lodge.recorded-joint-motion.v1",
                checkpoint_sha256=policy_adapter.artifact_sha256,
                configuration_sha256=policy_adapter.source_evidence_manifest_sha256,
            )
        evidence_root = task_root / "motion-policy-evidence"
        if evidence_root.exists():
            raise ValueError("motion-policy evidence directory already exists")
        evidence = FileEvidenceSink(evidence_root)
        executor = MotionPolicyExecutor(
            operation_run_id=str(request["operation_run_id"]),
            world_snapshot_id=str(scene["world_snapshot"]["id"]),
            world_snapshot_sha256=str(scene["world_snapshot"]["sha256"]),
            policy_artifact=artifact,
            robot=robot_adapter,
            policy=policy_adapter,
            safety_gate=drawer_runtime.build_safety_gate(
                spec=spec,
                joint_names=robot_adapter.joint_names,
                lower_limits=lower_limits[:8],
                upper_limits=upper_limits[:8],
                maximum_velocities=maximum_velocities[:8],
            ),
            evidence_sink=evidence,
        )
        writer.emit(
            "progress",
            stage="physics",
            detail=f"Franka {spec.motion_source} drawer execution started",
        )
        physics_dt = GPU_PHYSICS_DT_SECONDS
        initial_opening = drawer_runtime.drawer_opening(controller)
        isaac_version = list(get_version())
        cabinet_asset_sha256 = sha256_bytes(
            drawer_runtime.omni_bytes(omni.client, cabinet_path)
        )
        comparison_manifest = build_franka_drawer_comparison_manifest(
            spec=spec,
            world_snapshot=dict(scene["world_snapshot"]),
            root_frame_entity_id=scene["root_frame_entity_id"],
            role_entity_ids={
                "manipulator": manipulator["id"],
                "cabinet": cabinet_entity["id"],
                "drawer": drawer_entity["id"],
                "target": target_entity["id"],
            },
            entity_transforms=drawer_runtime.entity_transforms(
                robot_position,
                robot_orientation,
                cabinet_position,
                cabinet_orientation,
                drawer_position,
                drawer_orientation_wxyz,
                target_position,
                target_orientation_wxyz,
            ),
            requested_opening_m=requested_opening,
            initial_opening_m=initial_opening,
            initial_joint_positions=initial_joint_positions,
            joint_names=robot_adapter.joint_names,
            lower_limits=lower_limits[:8],
            upper_limits=upper_limits[:8],
            maximum_velocities=maximum_velocities[:8],
            cabinet_asset_sha256=cabinet_asset_sha256,
            site_model_source_sha256=world_stage["site_model_source_sha256"],
            instantiated_entity_ids=[
                item["entity_id"] for item in world_stage["instantiated_entities"]
            ],
            skipped_entity_ids=[item["entity_id"] for item in world_stage["skipped_entities"]],
            static_collider_count=world_stage["static_collider_count"],
            isaac_version=isaac_version,
            physics_dt_seconds=physics_dt,
            decimation=int(controller._decimation),
        )
        comparison_control = comparison_control_from_manifest(comparison_manifest)
        maximum_opening = 0.0
        samples = [
            drawer_runtime.drawer_sample(
                offset_seconds=0.0,
                initial_position_m=drawer_position,
                orientation_xyzw=drawer_orientation_xyzw,
                opening_m=0.0,
            )
        ]
        physics_steps = 0
        decimation = int(controller._decimation)
        reached_goal = False
        callback_error: list[Exception] = []

        def execute_after_physics_step(step_size: float, _context: Any) -> None:
            nonlocal physics_steps, maximum_opening, reached_goal
            if physics_steps >= spec.maximum_physics_steps or callback_error or reached_goal:
                return
            try:
                opening = drawer_runtime.drawer_opening(controller) - initial_opening
                maximum_opening = max(maximum_opening, opening)
                if opening_satisfies_goal(
                    opening_m=opening,
                    requested_m=requested_opening,
                    tolerance_m=spec.goal_tolerance_m,
                ):
                    reached_goal = True
                    return
                if physics_steps % decimation == 0:
                    executor.step(
                        phase="open_articulated_drawer",
                        goal_position_m=target_position,
                        goal_orientation_wxyz=target_orientation_wxyz,
                        monotonic_time_s=physics_steps * step_size,
                    )
                physics_steps += 1
            except Exception as error:
                callback_error.append(error)

        callback_id = SimulationManager.register_callback(
            execute_after_physics_step,
            IsaacEvents.POST_PHYSICS_STEP,
        )
        try:
            while (
                physics_steps < spec.maximum_physics_steps
                and not callback_error
                and not reached_goal
            ):
                simulation_app.update()
                opening = drawer_runtime.drawer_opening(controller) - initial_opening
                maximum_opening = max(maximum_opening, opening)
                if physics_steps % spec.observation_interval_steps == 0:
                    sample = drawer_runtime.drawer_sample(
                        offset_seconds=physics_steps * physics_dt,
                        initial_position_m=drawer_position,
                        orientation_xyzw=drawer_orientation_xyzw,
                        opening_m=opening,
                    )
                    samples.append(sample)
                    writer.emit(
                        "observation",
                        observation=drawer_runtime.drawer_observation(
                            sample,
                            entity_id=drawer_entity["id"],
                            frame_entity_id=scene["root_frame_entity_id"],
                        ),
                    )
                if physics_steps and physics_steps % 100 == 0:
                    writer.emit(
                        "progress",
                        stage="physics",
                        detail=f"Franka {spec.motion_source} drawer frame {physics_steps}",
                    )
        finally:
            SimulationManager.deregister_callback(callback_id)
        if callback_error:
            raise callback_error[0]
        app_utils.pause()
        final_opening = drawer_runtime.drawer_opening(controller) - initial_opening
        goal_error = abs(final_opening - requested_opening)
        if not opening_satisfies_goal(
            opening_m=final_opening,
            requested_m=requested_opening,
            tolerance_m=spec.goal_tolerance_m,
        ):
            raise RuntimeError(
                f"Franka {spec.motion_source} motion opened the drawer {final_opening:.6f} m; "
                f"the requested opening was {requested_opening:.6f} m"
            )
        final_sample = drawer_runtime.drawer_sample(
            offset_seconds=physics_steps * physics_dt,
            initial_position_m=drawer_position,
            orientation_xyzw=drawer_orientation_xyzw,
            opening_m=final_opening,
        )
        if not samples or samples[-1]["offset_seconds"] != final_sample["offset_seconds"]:
            samples.append(final_sample)
        writer.emit(
            "observation",
            observation=drawer_runtime.drawer_observation(
                final_sample,
                entity_id=drawer_entity["id"],
                frame_entity_id=scene["root_frame_entity_id"],
            ),
        )
        duration_seconds = physics_steps * physics_dt
        result = {
            "controller": (
                "FrankaOpenDrawerPolicy"
                if spec.motion_source == "learned"
                else "RecordedMotionPolicy"
            ),
            "motion_source": spec.motion_source,
            "isaac_version": isaac_version,
            "physics_device": "cuda:0",
            "physics_dt_seconds": physics_dt,
            "physics_steps": physics_steps,
            "simulation_time_s": duration_seconds,
            "operation_run_id": str(request["operation_run_id"]),
            "world_snapshot": dict(scene["world_snapshot"]),
            "manipulator_entity_id": manipulator["id"],
            "cabinet_entity_id": cabinet_entity["id"],
            "drawer_entity_id": drawer_entity["id"],
            "target_entity_id": target_entity["id"],
            "requested_opening_m": requested_opening,
            "final_opening_m": final_opening,
            "maximum_opening_m": maximum_opening,
            "goal_tolerance_m": spec.goal_tolerance_m,
            "execution_metrics": {
                "goal_error_m": goal_error,
                "duration_seconds": duration_seconds,
            },
            "comparison_control": comparison_control,
            "comparison_control_manifest": comparison_manifest,
            "spatial_outcome": {
                "schema": "lodge.spatial-outcome.v1",
                "frame_entity_id": scene["root_frame_entity_id"],
                "duration_seconds": duration_seconds,
                "trajectories": [{"entity_id": drawer_entity["id"], "samples": samples}],
            },
            "inference_count": len(evidence.records),
            "evidence_manifest_sha256": evidence.manifest_sha256(),
            "policy": artifact.as_payload(),
            "action_mapping": policy_adapter.action_mapping_payload(),
            "safety_configuration": {
                "arm_position_tolerance_radians": spec.arm_position_tolerance_radians,
                "gripper_position_tolerance_m": spec.gripper_position_tolerance_m,
                "arm_target_limit_overshoot_radians": (
                    spec.arm_target_limit_overshoot_radians
                ),
                "gripper_target_limit_overshoot_m": spec.gripper_target_limit_overshoot_m,
                "measured_velocity_tolerance_fraction": (
                    drawer_runtime.MEASURED_VELOCITY_TOLERANCE_FRACTION
                ),
            },
            "cabinet_asset_sha256": cabinet_asset_sha256,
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
        outputs = [
            write_json_artifact(task_root, "task-report.json", result),
            write_evidence_archive(
                evidence_root,
                task_root / "outputs" / "motion-policy-evidence.tar",
            ),
        ]
        result["output_artifacts"] = outputs
        writer.emit(
            "result",
            detail=f"Franka {spec.motion_source} drawer execution completed",
            result=result,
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
