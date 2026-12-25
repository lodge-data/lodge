#!/usr/bin/env python3
"""Run a hash-attested H1 learned-locomotion acceptance in real Isaac Sim."""

from __future__ import annotations

import argparse
import json
import math
import time
import traceback
from pathlib import Path
from typing import Any

try:
    from .h1_learned_motion import (
        H1JointRobotAdapter,
        H1PolicyAdapter,
        JointPositionSafetyGate,
        PlanarGoalLimits,
    )
    from .motion_policy_evidence import FileEvidenceSink, canonical_json, sha256_bytes
    from .motion_policy_executor import MotionPolicyExecutor, PolicyArtifact
except ImportError:
    from h1_learned_motion import (
        H1JointRobotAdapter,
        H1PolicyAdapter,
        JointPositionSafetyGate,
        PlanarGoalLimits,
    )
    from motion_policy_evidence import FileEvidenceSink, canonical_json, sha256_bytes
    from motion_policy_executor import MotionPolicyExecutor, PolicyArtifact


def _write_status(output_dir: Path, *, phase: str, error: BaseException | None = None) -> None:
    payload: dict[str, Any] = {"phase": phase}
    if error is not None:
        payload.update(
            {
                "error_type": type(error).__name__,
                "error": str(error),
                "traceback": traceback.format_exc(),
            }
        )
    temporary = output_dir / "status.json.tmp"
    temporary.write_bytes(canonical_json(payload) + b"\n")
    temporary.replace(output_dir / "status.json")


def _omni_bytes(client: Any, path: str) -> bytes:
    result, _version, content = client.read_file(path)
    if result != client.Result.OK:
        raise ValueError(f"could not read policy artifact: {path} ({result})")
    return bytes(memoryview(content))


def _first_row(value: Any, *, label: str) -> list[float]:
    array = value.numpy() if hasattr(value, "numpy") else value
    if hasattr(array, "tolist"):
        array = array.tolist()
    if not isinstance(array, list) or len(array) != 1 or not isinstance(array[0], list):
        raise ValueError(f"{label} must contain exactly one row")
    result = [float(component) for component in array[0]]
    if not all(math.isfinite(component) for component in result):
        raise ValueError(f"{label} must be finite")
    return result


def _joint_limits(robot: Any) -> tuple[list[float], list[float]]:
    lower, upper = robot.get_dof_limits()
    return (
        _first_row(lower, label="H1 lower joint limits"),
        _first_row(upper, label="H1 upper joint limits"),
    )


def _joint_maximum_velocities(robot: Any) -> list[float]:
    return _first_row(
        robot.get_dof_max_velocities(),
        label="H1 maximum joint velocities",
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--operation-run-id", required=True)
    parser.add_argument("--world-snapshot-id", required=True)
    parser.add_argument("--world-snapshot-sha256", required=True)
    parser.add_argument("--goal-x", type=float, required=True)
    parser.add_argument("--goal-y", type=float, required=True)
    parser.add_argument("--frames", type=int, default=600)
    parser.add_argument("--timeout-seconds", type=float, default=300.0)
    parser.add_argument("--headless", action="store_true")
    args = parser.parse_args()
    if args.output_dir.exists():
        raise ValueError("H1 acceptance output directory already exists")
    if not 60 <= args.frames <= 10_000:
        raise ValueError("H1 acceptance frames must be between 60 and 10000")
    if not math.isfinite(args.timeout_seconds) or not 10 <= args.timeout_seconds <= 3_600:
        raise ValueError("H1 acceptance timeout must be between 10 and 3600 seconds")
    args.output_dir.mkdir(parents=True)
    _write_status(args.output_dir, phase="starting_isaac")

    from isaacsim import SimulationApp

    simulation_app = SimulationApp({"headless": args.headless})
    exit_code = 0
    try:
        _write_status(args.output_dir, phase="loading_runtime")
        import omni.client
        import warp as wp
        from isaacsim.core.deprecation_manager import import_module
        from isaacsim.core.experimental.objects import DomeLight, GroundPlane
        from isaacsim.core.experimental.utils import app as app_utils
        from isaacsim.core.simulation_manager import SimulationManager
        from isaacsim.core.simulation_manager.impl.isaac_events import IsaacEvents
        from isaacsim.core.version import get_version
        from isaacsim.robot.policy.examples.robots import H1FlatTerrainPolicy
        from isaacsim.storage.native import get_assets_root_path

        torch = import_module("torch")
        SimulationManager.set_backend("torch")
        SimulationManager.set_physics_sim_device("cuda:0")
        GroundPlane("/World/ground_plane")
        DomeLight("/World/DomeLight").set_intensities(1000)
        _write_status(args.output_dir, phase="loading_h1_assets")
        controller = H1FlatTerrainPolicy(
            prim_path="/World/H1",
            position=[0.0, 0.0, 1.05],
        )
        SimulationManager.setup_simulation(dt=float(controller._dt), device="cuda:0")
        app_utils.update_app(steps=10)
        app_utils.play()
        app_utils.update_app(steps=2)
        _write_status(args.output_dir, phase="initializing_h1")
        controller.initialize()
        controller.post_reset()
        _write_status(args.output_dir, phase="reading_initial_state")
        start_position = _first_row(controller.robot.get_world_poses()[0], label="start pose")
        lower_limits, upper_limits = _joint_limits(controller.robot)
        maximum_velocities = _joint_maximum_velocities(controller.robot)
        (args.output_dir / "robot_limits.json").write_bytes(
            canonical_json(
                {
                    "joint_names": list(controller.robot.dof_names),
                    "lower_position_limits": lower_limits,
                    "upper_position_limits": upper_limits,
                    "maximum_velocities": maximum_velocities,
                }
            )
            + b"\n"
        )

        assets_root = get_assets_root_path()
        if not assets_root:
            raise ValueError("Isaac assets root is unavailable")
        policy_path = f"{assets_root}/Isaac/Samples/Policies/h1/physx_policy.pt"
        configuration_path = f"{assets_root}/Isaac/Samples/Policies/h1/physx_env.yaml"
        policy_bytes = _omni_bytes(omni.client, policy_path)
        configuration_bytes = _omni_bytes(omni.client, configuration_path)
        artifact = PolicyArtifact(
            name="nvidia-h1-flat-terrain",
            version="isaac-sim-6.0.1-physx",
            checkpoint_sha256=sha256_bytes(policy_bytes),
            configuration_sha256=sha256_bytes(configuration_bytes),
        )
        evidence = FileEvidenceSink(args.output_dir)
        executor = MotionPolicyExecutor(
            operation_run_id=args.operation_run_id,
            world_snapshot_id=args.world_snapshot_id,
            world_snapshot_sha256=args.world_snapshot_sha256,
            policy_artifact=artifact,
            robot=H1JointRobotAdapter(controller, torch=torch, warp=wp),
            policy=H1PolicyAdapter(
                controller,
                torch=torch,
                limits=PlanarGoalLimits(
                    position_tolerance_m=0.15,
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
        decimation = int(controller._decimation)
        goal = [args.goal_x, args.goal_y, start_position[2]]
        _write_status(args.output_dir, phase="executing_policy")
        physics_frame = 0
        simulation_time_s = 0.0
        callback_error: list[Exception] = []

        def execute_after_physics_step(step_size: float, _context: Any) -> None:
            nonlocal physics_frame, simulation_time_s
            if physics_frame >= args.frames or callback_error:
                return
            try:
                if physics_frame % decimation == 0:
                    executor.step(
                        phase="navigate_to_spatial_goal",
                        goal_position_m=goal,
                        goal_orientation_wxyz=[1.0, 0.0, 0.0, 0.0],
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
        deadline = time.monotonic() + args.timeout_seconds
        try:
            while physics_frame < args.frames and not callback_error:
                if time.monotonic() >= deadline:
                    raise TimeoutError("H1 acceptance exceeded its wall-clock deadline")
                simulation_app.update()
        finally:
            SimulationManager.deregister_callback(callback_id)
        if callback_error:
            raise callback_error[0]
        app_utils.pause()
        final_position = _first_row(controller.robot.get_world_poses()[0], label="final pose")
        planar_error = math.dist(final_position[:2], goal[:2])
        if final_position[2] < 0.5:
            raise ValueError("H1 fell below the configured upright-height bound")
        if planar_error >= math.dist(start_position[:2], goal[:2]):
            raise ValueError("H1 learned policy did not reduce spatial-goal error")
        result = {
            "status": "passed",
            "isaac_version": list(get_version()),
            "operation_run_id": args.operation_run_id,
            "world_snapshot_id": args.world_snapshot_id,
            "world_snapshot_sha256": args.world_snapshot_sha256,
            "policy": artifact.as_payload(),
            "start_position_m": start_position,
            "goal_position_m": goal,
            "final_position_m": final_position,
            "final_planar_error_m": planar_error,
            "physics_steps": physics_frame,
            "simulation_time_s": simulation_time_s,
            "inference_count": len(evidence.records),
            "evidence_manifest_sha256": evidence.manifest_sha256(),
        }
        (args.output_dir / "result.json").write_bytes(canonical_json(result) + b"\n")
        _write_status(args.output_dir, phase="passed")
        print(json.dumps(result, indent=2, sort_keys=True), flush=True)
    except Exception as error:
        exit_code = 1
        _write_status(args.output_dir, phase="failed", error=error)
        raise
    finally:
        simulation_app.close(exit_code=exit_code)


if __name__ == "__main__":
    main()
