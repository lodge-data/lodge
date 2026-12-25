#!/usr/bin/env python3
"""Drive bounded ontology-selected joints in a hash-attested USD physics scene."""

from __future__ import annotations

import argparse
import json
import math
import traceback
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

try:
    from .articulation_contract import (
        PHYSICS_SCENE_INPUT,
        ArticulationCommand,
        JointCandidate,
        layer_asset_dependencies,
        parse_articulation_command,
        select_joint,
        validate_composition_closed_usda,
    )
    from .bound_physics_stage import entity_root, export_continued_stage
    from .collision_replacement import (
        activate_collision_replacements,
        disable_pre_actuation_occlusion,
    )
    from .franka_pick_place import EventWriter, _world_observation
    from .physics_stage_observation import sample_stage_visibility
    from .task_input_artifacts import verified_input_path
    from .world_scene import materialize_world_scene
except ImportError:
    from articulation_contract import (
        PHYSICS_SCENE_INPUT,
        ArticulationCommand,
        JointCandidate,
        layer_asset_dependencies,
        parse_articulation_command,
        select_joint,
        validate_composition_closed_usda,
    )
    from bound_physics_stage import entity_root, export_continued_stage  # type: ignore[no-redef]
    from collision_replacement import (  # type: ignore[no-redef]
        activate_collision_replacements,
        disable_pre_actuation_occlusion,
    )
    from franka_pick_place import EventWriter, _world_observation
    from physics_stage_observation import sample_stage_visibility  # type: ignore[no-redef]
    from task_input_artifacts import verified_input_path
    from world_scene import materialize_world_scene  # type: ignore[no-redef]

USD_CONTENT_TYPES = frozenset({"application/vnd.pixar.usd", "model/vnd.usda"})


def _joint_candidates(stage: Any, entity_root: Any) -> list[JointCandidate]:
    from pxr import UsdPhysics

    root_path = str(entity_root.GetPath())
    prefix = f"{root_path}/"
    candidates = []
    for prim in stage.Traverse():
        prim_path = str(prim.GetPath())
        if not prim_path.startswith(prefix) or not (
            prim.IsA(UsdPhysics.PrismaticJoint) or prim.IsA(UsdPhysics.RevoluteJoint)
        ):
            continue
        axis = prim.GetAttribute("physics:axis").Get()
        lower = prim.GetAttribute("physics:lowerLimit").Get()
        upper = prim.GetAttribute("physics:upperLimit").Get()
        body_targets = prim.GetRelationship("physics:body1").GetTargets()
        if len(body_targets) != 1:
            continue
        body_path = str(body_targets[0])
        if body_path != root_path and not body_path.startswith(prefix):
            raise ValueError("articulation joint targets a movable body outside its entity")
        if not all(
            isinstance(value, (int, float)) and math.isfinite(float(value))
            for value in (lower, upper)
        ):
            continue
        candidates.append(
            JointCandidate(
                prim_path=prim_path,
                type_name=prim.GetTypeName(),
                axis=str(axis),
                lower_limit=float(lower),
                upper_limit=float(upper),
                body1_path=body_path,
            )
        )
    return candidates


def _configure_drive(
    stage: Any,
    selected: JointCandidate,
    command: ArticulationCommand,
    *,
    target_position: float,
) -> None:
    from pxr import UsdPhysics

    joint = stage.GetPrimAtPath(selected.prim_path)
    drive_name = "angular" if selected.type_name == "PhysicsRevoluteJoint" else "linear"
    drive = UsdPhysics.DriveAPI.Apply(joint, drive_name)
    drive.CreateTypeAttr("force")
    drive.CreateTargetPositionAttr(target_position)
    drive.CreateStiffnessAttr(command.stiffness)
    drive.CreateDampingAttr(command.damping)
    drive.CreateMaxForceAttr(command.max_force)


def _motion(initial: dict[str, Any], final: dict[str, Any]) -> dict[str, float]:
    translation = math.dist(initial["position_m"], final["position_m"])
    first = initial["orientation_quaternion_xyzw"]
    second = final["orientation_quaternion_xyzw"]
    dot = min(1.0, abs(sum(first[index] * second[index] for index in range(4))))
    rotation_degrees = math.degrees(2.0 * math.acos(dot))
    return {"translation_m": translation, "rotation_degrees": rotation_degrees}


def _body_pose(stage: Any, prim_path: str, *, frame_entity_id: str) -> dict[str, Any]:
    observation = _world_observation(
        stage,
        prim_path=prim_path,
        entity_id="00000000-0000-0000-0000-000000000000",
        frame_entity_id=frame_entity_id,
    )
    return {
        "captured_at": datetime.now(timezone.utc).isoformat(),
        "position_m": observation["position_m"],
        "orientation_quaternion_xyzw": observation["orientation_quaternion_xyzw"],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--request", type=Path, required=True)
    parser.add_argument("--events", type=Path, required=True)
    parser.add_argument("--headless", action="store_true")
    args, _unknown = parser.parse_known_args()
    writer = EventWriter(args.events)
    request = json.loads(args.request.read_text(encoding="utf-8"))
    command = parse_articulation_command(request)
    scene = materialize_world_scene(args.request) if command.observation_frames else None
    scene_path = verified_input_path(
        args.request,
        request,
        name=PHYSICS_SCENE_INPUT,
        content_types=USD_CONTENT_TYPES,
    )
    validate_composition_closed_usda(scene_path)

    from isaacsim import SimulationApp

    simulation_app = SimulationApp({"headless": args.headless})
    exit_code = 0
    try:
        import isaacsim.core.experimental.utils.app as app_utils
        import omni.usd
        from isaacsim.core.simulation_manager import SimulationManager
        from isaacsim.core.version import get_version
        from pxr import Sdf

        context = omni.usd.get_context()
        root_layer = Sdf.Layer.FindOrOpen(str(scene_path))
        if root_layer is None:
            raise ValueError("physics scene is not a valid USDA layer")
        dependencies = layer_asset_dependencies(root_layer)
        if dependencies:
            raise ValueError("physics scene must not resolve external dependencies")
        if not context.open_stage(str(scene_path)):
            raise RuntimeError("Isaac could not open the attested physics scene")
        app_utils.update_app(steps=30)
        stage = context.get_stage()
        articulation_root = entity_root(stage, command.entity_id)
        candidates = _joint_candidates(stage, articulation_root)
        selected = select_joint(candidates, command)
        selections = [(selected, command.target_position)]
        selections.extend(
            (select_joint(candidates, additional), additional.target_position)
            for additional in command.additional_joints
        )
        root_frame = request.get("root_frame") or {}
        frame_entity_id = str(root_frame.get("entity_id") or "")
        if not frame_entity_id:
            raise ValueError("articulation command requires a root frame entity")
        initial_by_path = {
            joint.prim_path: _body_pose(
                stage, joint.body1_path, frame_entity_id=frame_entity_id
            )
            for joint, _target in selections
        }
        initial = initial_by_path[selected.prim_path]
        trajectory = [initial]
        SimulationManager.setup_simulation(dt=1.0 / 60.0, device="cpu")
        SimulationManager.get_physics_scenes()[0].set_enabled_gpu_dynamics(False)
        app_utils.play()
        app_utils.pause()
        collision_replacements = activate_collision_replacements(stage)
        app_utils.update_app(steps=1)
        app_utils.play()
        before_visibility = None
        if scene is not None:
            writer.emit("progress", stage="observing_before", detail="Sampling closed articulation")
            before_visibility = sample_stage_visibility(
                request=request,
                scene=scene,
                stage=stage,
                frames=command.observation_frames,
                step=simulation_app.update,
                writer=writer,
            )
        app_utils.pause()
        disabled_occlusion_paths = disable_pre_actuation_occlusion(stage)
        app_utils.update_app(steps=1)
        app_utils.play()
        for sequence_index, (joint, target_position) in enumerate(selections):
            _configure_drive(
                stage,
                joint,
                command,
                target_position=target_position,
            )
            writer.emit(
                "progress",
                stage="actuating",
                detail=(
                    f"Driving articulation joint {sequence_index + 1} of {len(selections)}"
                ),
            )
            for frame in range(1, command.settle_frames + 1):
                simulation_app.update()
                if joint.prim_path == selected.prim_path and frame % 30 == 0:
                    trajectory.append(
                        _body_pose(stage, selected.body1_path, frame_entity_id=frame_entity_id)
                    )
        final_by_path = {
            joint.prim_path: _body_pose(
                stage, joint.body1_path, frame_entity_id=frame_entity_id
            )
            for joint, _target in selections
        }
        final = final_by_path[selected.prim_path]
        if trajectory[-1] != final:
            trajectory.append(final)
        after_visibility = None
        if scene is not None:
            writer.emit("progress", stage="observing_after", detail="Sampling open articulation")
            after_visibility = sample_stage_visibility(
                request=request,
                scene=scene,
                stage=stage,
                frames=command.observation_frames,
                step=simulation_app.update,
                writer=writer,
            )
        app_utils.pause()
        outputs = (
            [export_continued_stage(stage, args.request.parent)]
            if command.emit_continued_stage
            else []
        )
        writer.emit(
            "result",
            detail="Articulation command completed",
            result={
                "controller": "UsdPhysicsJointDrive",
                "entity_id": command.entity_id,
                "joint_prim_path": selected.prim_path,
                "joint_type": selected.type_name,
                "joint_axis": selected.axis,
                "joint_limits": [selected.lower_limit, selected.upper_limit],
                "target_position": command.target_position,
                "body_prim_path": selected.body1_path,
                "body_motion": _motion(initial, final),
                "body_trajectory": trajectory,
                "joint_commands": [
                    {
                        "joint_prim_path": joint.prim_path,
                        "joint_type": joint.type_name,
                        "joint_axis": joint.axis,
                        "joint_limits": [joint.lower_limit, joint.upper_limit],
                        "target_position": target_position,
                        "body_prim_path": joint.body1_path,
                        "body_motion": _motion(
                            initial_by_path[joint.prim_path],
                            final_by_path[joint.prim_path],
                        ),
                    }
                    for joint, target_position in selections
                ],
                "isaac_version": list(get_version()),
                "physics_device": "cpu",
                "gpu_dynamics": False,
                "physics_dt_seconds": 1.0 / 60.0,
                "frames": command.settle_frames * len(selections),
                "input_artifact": PHYSICS_SCENE_INPUT,
                "activated_collision_replacement_paths": collision_replacements,
                "disabled_pre_actuation_occlusion_paths": disabled_occlusion_paths,
                "visibility_before": before_visibility,
                "visibility_after": after_visibility,
                "output_artifacts": outputs,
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
