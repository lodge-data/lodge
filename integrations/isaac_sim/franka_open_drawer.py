#!/usr/bin/env python3
"""Pull one prismatic drawer proxy with a Franka gripper in Isaac Sim 6.x."""

from __future__ import annotations

import argparse
import json
import math
import traceback
from pathlib import Path
from typing import Any

try:
    from .evaluator_world import instantiate_physical_world
    from .franka_pick_place import (
        EventWriter,
        _box_dimensions,
        _compensated_target_position,
        _enable_required_extension,
        _scene_position,
        _world_observation,
    )
    from .world_scene import materialize_world_scene, role_entity
except ImportError:
    from evaluator_world import instantiate_physical_world
    from franka_pick_place import (
        EventWriter,
        _box_dimensions,
        _compensated_target_position,
        _enable_required_extension,
        _scene_position,
        _world_observation,
    )
    from world_scene import materialize_world_scene, role_entity


def _bounded_number(
    value: object,
    *,
    label: str,
    minimum: float,
    maximum: float,
) -> float:
    number = float(value)
    if not math.isfinite(number) or not minimum <= number <= maximum:
        raise ValueError(f"{label} must be between {minimum:g} and {maximum:g}")
    return number


def _define_static_anchor(stage: Any, position: list[float]) -> str:
    from pxr import Gf, UsdGeom, UsdPhysics

    path = "/World/DrawerAnchor"
    cube = UsdGeom.Cube.Define(stage, path)
    cube.CreateSizeAttr(1.0)
    cube.AddTranslateOp().Set(Gf.Vec3d(*position))
    cube.AddScaleOp().Set(Gf.Vec3d(0.04, 0.04, 0.04))
    cube.CreateDisplayColorAttr().Set([Gf.Vec3f(0.15, 0.18, 0.22)])
    UsdPhysics.CollisionAPI.Apply(cube.GetPrim())
    return path


def _constrain_drawer(
    stage: Any,
    *,
    item_path: str,
    item_position: list[float],
    lower_limit_m: float,
    upper_limit_m: float,
    mass_kg: float,
    damping: float,
) -> None:
    from pxr import Gf, Sdf, UsdPhysics

    anchor_position = [item_position[0] + 0.12, item_position[1], item_position[2]]
    anchor_path = _define_static_anchor(stage, anchor_position)
    item_prim = stage.GetPrimAtPath(item_path)
    if not item_prim.IsValid():
        raise RuntimeError("drawer proxy rigid body is unavailable")
    UsdPhysics.MassAPI.Apply(item_prim).CreateMassAttr().Set(mass_kg)

    joint = UsdPhysics.PrismaticJoint.Define(stage, "/World/DrawerJoint")
    joint.CreateAxisAttr("X")
    joint.CreateLowerLimitAttr(lower_limit_m)
    joint.CreateUpperLimitAttr(upper_limit_m)
    joint.CreateBody0Rel().SetTargets([Sdf.Path(anchor_path)])
    joint.CreateBody1Rel().SetTargets([Sdf.Path(item_path)])
    joint.CreateLocalPos0Attr().Set(Gf.Vec3f(-0.12, 0.0, 0.0))
    joint.CreateLocalRot0Attr().Set(Gf.Quatf(1.0))
    joint.CreateLocalPos1Attr().Set(Gf.Vec3f(0.0))
    joint.CreateLocalRot1Attr().Set(Gf.Quatf(1.0))
    drive = UsdPhysics.DriveAPI.Apply(joint.GetPrim(), "linear")
    drive.CreateTypeAttr("force")
    drive.CreateStiffnessAttr(0.0)
    drive.CreateDampingAttr(damping)
    drive.CreateTargetVelocityAttr(0.0)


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
    if request.get("task_type") != "isaac.franka.open_drawer.v1":
        raise ValueError("drawer runner received an unsupported task type")
    scene = materialize_world_scene(args.request)
    entities = {
        "resource": role_entity(scene, "manipulator"),
        "item": role_entity(scene, "articulation"),
        "destination": role_entity(scene, "target"),
        "root": {"entity_id": scene["root_frame_entity_id"]},
    }
    item_position = _scene_position(entities["item"], label="drawer position")
    target_position = _scene_position(entities["destination"], label="open target position")
    item_size = _box_dimensions(entities["item"], label="drawer")
    parameters = request.get("parameters") or {}
    lower_limit = _bounded_number(
        parameters.get("joint_lower_limit_m", -0.3),
        label="joint lower limit",
        minimum=-0.5,
        maximum=0.0,
    )
    upper_limit = _bounded_number(
        parameters.get("joint_upper_limit_m", 0.0),
        label="joint upper limit",
        minimum=0.0,
        maximum=0.1,
    )
    requested_displacement = target_position[0] - item_position[0]
    if not lower_limit <= requested_displacement <= upper_limit:
        raise ValueError("open target is outside the governed drawer joint limits")
    mass_kg = _bounded_number(
        parameters.get("mass_kg", 0.25), label="drawer mass", minimum=0.05, maximum=20.0
    )
    damping = _bounded_number(
        parameters.get("joint_damping", 1.0),
        label="joint damping",
        minimum=0.0,
        maximum=100.0,
    )

    from isaacsim import SimulationApp

    simulation_app = SimulationApp({"headless": args.headless})
    try:
        import isaacsim.core.experimental.utils.app as app_utils
        import numpy as np
        from isaacsim.core.experimental.objects import DomeLight, GroundPlane
        from isaacsim.core.experimental.utils.stage import get_current_stage
        from isaacsim.core.simulation_manager import SimulationManager
        from isaacsim.core.version import get_version

        _enable_required_extension(
            app_utils,
            "isaacsim.robot.experimental.manipulators.examples",
        )
        from isaacsim.robot.experimental.manipulators.examples.franka import FrankaPickPlace

        GroundPlane("/World/ground_plane")
        DomeLight("/World/DomeLight").set_intensities(1000)
        controller = FrankaPickPlace()
        controller.setup_scene(
            cube_initial_position=np.asarray(item_position),
            cube_size=np.asarray(item_size),
            target_position=np.asarray(target_position),
        )
        stage = get_current_stage()
        _constrain_drawer(
            stage,
            item_path="/World/Cube",
            item_position=item_position,
            lower_limit_m=lower_limit,
            upper_limit_m=upper_limit,
            mass_kg=mass_kg,
            damping=damping,
        )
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
        SimulationManager.setup_simulation(dt=1.0 / 60.0, device="cpu")
        SimulationManager.get_physics_scenes()[0].set_enabled_gpu_dynamics(False)
        app_utils.play()
        app_utils.update_app(steps=20)
        controller.reset()
        robot = controller.robot
        downward = robot.get_downward_orientation()
        phases = (
            ("approach", 80, [item_position[0], item_position[1], item_position[2] + 0.22]),
            ("grasp", 60, [item_position[0], item_position[1], item_position[2] + 0.10]),
            ("close", 40, None),
            ("pull", 180, target_position),
            ("hold", 30, None),
        )
        frame_count = 0
        grasp_offset: list[float] | None = None
        for phase, frames, goal in phases:
            if phase == "pull":
                current_item = controller.cube.get_world_poses()[0].numpy()[0].tolist()
                current_end_effector = robot.get_current_state()[1][0].tolist()
                goal, grasp_offset = _compensated_target_position(
                    target_position,
                    current_end_effector,
                    current_item,
                )
            writer.emit("progress", stage=phase, detail=f"Franka drawer phase: {phase}")
            for _ in range(frames):
                simulation_app.update()
                if phase == "close":
                    robot.close_gripper()
                elif goal is not None:
                    robot.set_end_effector_pose(
                        position=np.asarray(goal),
                        orientation=downward,
                    )
                frame_count += 1
                if frame_count % 10 == 0:
                    for prim_path, role in (
                        ("/World/robot", "resource"),
                        ("/World/Cube", "item"),
                    ):
                        writer.emit(
                            "observation",
                            observation=_world_observation(
                                stage,
                                prim_path=prim_path,
                                entity_id=entities[role]["id"],
                                frame_entity_id=entities["root"]["entity_id"],
                            ),
                        )
        final_item = _world_observation(
            stage,
            prim_path="/World/Cube",
            entity_id=entities["item"]["id"],
            frame_entity_id=entities["root"]["entity_id"],
        )
        displacement = final_item["position_m"][0] - item_position[0]
        writer.emit("observation", observation=final_item)
        writer.emit(
            "result",
            detail="Franka drawer pull completed",
            result={
                "controller": "FrankaDrawerPull",
                "isaac_version": list(get_version()),
                "physics_device": "cpu",
                "gpu_dynamics": False,
                "physics_dt_seconds": 1.0 / 60.0,
                "frames": frame_count,
                "headless": args.headless,
                "drawer_displacement_m": displacement,
                "joint_limits_m": [lower_limit, upper_limit],
                "mass_kg": mass_kg,
                "joint_damping": damping,
                "grasp_offset_m": grasp_offset,
                "world_scene": world_stage,
            },
        )
        app_utils.stop()
    except Exception as exc:
        writer.emit("error", error=str(exc), traceback=traceback.format_exc())
        raise
    finally:
        simulation_app.close()


if __name__ == "__main__":
    main()
