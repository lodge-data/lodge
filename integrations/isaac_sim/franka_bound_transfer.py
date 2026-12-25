#!/usr/bin/env python3
"""Use a real Franka articulation to transfer an ontology-bound rigid payload."""
import argparse
import json
import math
import traceback
from pathlib import Path
from typing import Any

try:
    from . import franka_transfer_result as transfer_result
    from . import franka_transfer_safety as safety
    from .articulation_contract import (
        PHYSICS_SCENE_INPUT,
        layer_asset_dependencies,
        validate_composition_closed_usda,
    )
    from .bound_physics_stage import entity_root, export_continued_stage, observation_prim
    from .bounded_pose_transfer import WaypointConvergenceError
    from .cumotion_scene_planner import CollisionFreePlanError, create_cumotion_scene_planner
    from .entity_geometry import entity_dimensions, entity_orientation_wxyz, entity_position
    from .franka_bound_transfer_contract import parse_franka_bound_transfer
    from .franka_grasp import (
        ROBOT_PATH,
        apply_finger_pad_material,
        classify_robot_contact,
        contact_diagnostics,
        physical_grasp_state,
        refine_contact_classification,
        retained_offset_in_tool_frame,
        retention_diagnostics,
        rigid_pose,
    )
    from .franka_pick_place import (
        EventWriter,
        _compensated_target_position,
        _enable_required_extension,
        _world_observation,
    )
    from .franka_transfer_geometry import resolve_transfer_geometry
    from .franka_visual_evidence import FrankaTransferVisualEvidence
    from .planned_pose_transfer import PlannedMotionLimits, PlannedPoseTransfer
    from .task_input_artifacts import verified_input_path
    from .world_scene import materialize_world_scene, role_entity
except ImportError:
    import franka_transfer_result as transfer_result
    import franka_transfer_safety as safety
    from articulation_contract import (
        PHYSICS_SCENE_INPUT,
        layer_asset_dependencies,
        validate_composition_closed_usda,
    )
    from bound_physics_stage import entity_root, export_continued_stage, observation_prim
    from bounded_pose_transfer import WaypointConvergenceError
    from cumotion_scene_planner import CollisionFreePlanError, create_cumotion_scene_planner
    from entity_geometry import entity_dimensions, entity_orientation_wxyz, entity_position
    from franka_bound_transfer_contract import parse_franka_bound_transfer
    from franka_grasp import (
        ROBOT_PATH,
        apply_finger_pad_material,
        classify_robot_contact,
        contact_diagnostics,
        physical_grasp_state,
        refine_contact_classification,
        retained_offset_in_tool_frame,
        retention_diagnostics,
        rigid_pose,
    )
    from franka_pick_place import (
        EventWriter,
        _compensated_target_position,
        _enable_required_extension,
        _world_observation,
    )
    from franka_transfer_geometry import resolve_transfer_geometry
    from franka_visual_evidence import FrankaTransferVisualEvidence
    from planned_pose_transfer import PlannedMotionLimits, PlannedPoseTransfer
    from task_input_artifacts import verified_input_path
    from world_scene import materialize_world_scene, role_entity
USD_CONTENT_TYPES = frozenset({"application/vnd.pixar.usd", "model/vnd.usda"})
DESTINATION_PATH = "/World/LodgeFrankaDestination"
TRANSIENT_PATHS = (ROBOT_PATH, DESTINATION_PATH)
def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--request", type=Path, required=True)
    parser.add_argument("--events", type=Path, required=True)
    parser.add_argument("--headless", action="store_true")
    args, _unknown = parser.parse_known_args()
    writer = EventWriter(args.events)
    request = json.loads(args.request.read_text(encoding="utf-8"))
    command = parse_franka_bound_transfer(request)
    scene = materialize_world_scene(args.request)
    scene_path = verified_input_path(
        args.request,
        request,
        name=PHYSICS_SCENE_INPUT,
        content_types=USD_CONTENT_TYPES,
    )
    validate_composition_closed_usda(scene_path)
    manipulator = role_entity(scene, "manipulator")
    payload = role_entity(scene, "payload")
    destination = role_entity(scene, "destination")
    base_position = entity_position(manipulator, label="manipulator")
    base_orientation = entity_orientation_wxyz(manipulator, label="manipulator")
    payload_belief = entity_position(payload, label="payload")
    payload_dimensions = entity_dimensions(payload, label="payload")
    destination_position = entity_position(destination, label="destination")
    destination_dimensions = entity_dimensions(destination, label="destination")
    geometry = resolve_transfer_geometry(
        command=command,
        base_position=base_position,
        payload_belief=payload_belief,
        payload_dimensions=payload_dimensions,
        destination_position=destination_position,
        destination_dimensions=destination_dimensions,
    )
    delivery_position = geometry["delivery"]
    orientation_staging_position = geometry["orientation_staging"]
    reachability = geometry["reachability"]
    retreat_staging_position = geometry["retreat_staging"]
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
        from omni.physics.core import ContactEventType
        from omni.physx import get_physx_simulation_interface
        from pxr import PhysicsSchemaTools, PhysxSchema, Sdf, UsdPhysics

        _enable_required_extension(app_utils, "isaacsim.robot.experimental.manipulators.examples")
        _enable_required_extension(app_utils, "isaacsim.robot_motion.cumotion")
        _enable_required_extension(
            app_utils, "isaacsim.robot_motion.experimental.motion_generation"
        )
        from isaacsim.robot.experimental.manipulators.examples.franka.franka import Franka

        context = omni.usd.get_context()
        root_layer = Sdf.Layer.FindOrOpen(str(scene_path))
        if root_layer is None or layer_asset_dependencies(root_layer):
            raise ValueError("Franka bound transfer requires a dependency-free USDA stage")
        if not context.open_stage(str(scene_path)):
            raise RuntimeError("Isaac could not open the attested physics scene")
        app_utils.update_app(steps=30)
        stage = context.get_stage()
        payload_root = entity_root(stage, command.payload_entity_id)
        payload_prim = observation_prim(stage, payload_root)
        payload_path = str(payload_prim.GetPath())
        payload_rigid = RigidPrim(paths=payload_path)
        initial_payload, _ = rigid_pose(payload_rigid)
        if math.dist(initial_payload, payload_belief) > command.belief_tolerance_m:
            raise ValueError("corrected Lodge payload belief does not match the continued stage")
        destination_prim = Cube(
            paths=DESTINATION_PATH,
            positions=np.asarray(destination_position),
            sizes=1.0,
            scales=np.asarray(destination_dimensions),
            colors="green",
        )
        GeomPrim(paths=destination_prim.paths, apply_collision_apis=True)
        robot = Franka(robot_path=ROBOT_PATH, create_robot=True)
        robot.set_world_poses(
            positions=np.asarray(base_position), orientations=np.asarray(base_orientation)
        )
        app_utils.update_app(steps=30)
        finger_pad_material = apply_finger_pad_material(stage)
        contacts: list[dict[str, Any]] = []
        visual_evidence: FrankaTransferVisualEvidence | None = None
        steps = 0
        grasp_active = False
        payload_proximity_allowed = False
        control_started = False
        for prim in stage.Traverse():
            is_robot_body = str(prim.GetPath()).startswith(f"{ROBOT_PATH}/") and prim.HasAPI(
                UsdPhysics.RigidBodyAPI
            )
            if is_robot_body:
                PhysxSchema.PhysxContactReportAPI.Apply(prim).CreateThresholdAttr().Set(0.0)

        def record_contacts(headers: Any, data: Any) -> None:
            for header in headers:
                if header.type == ContactEventType.CONTACT_LOST:
                    continue
                first = str(PhysicsSchemaTools.intToSdfPath(header.collider0))
                second = str(PhysicsSchemaTools.intToSdfPath(header.collider1))
                classification = classify_robot_contact(
                    first,
                    second,
                    payload_root_path=str(payload_root.GetPath()),
                    grasp_active=grasp_active,
                    payload_proximity_allowed=payload_proximity_allowed,
                )
                if classification:
                    points = []
                    for index in range(
                        header.contact_data_offset,
                        header.contact_data_offset + header.num_contact_data,
                    ):
                        point = data[index]
                        points.append(
                            {
                                "position_m": [float(value) for value in point.position],
                                "normal": [float(value) for value in point.normal],
                                "impulse": [float(value) for value in point.impulse],
                                "separation_m": float(point.separation),
                            }
                        )
                    classification = refine_contact_classification(
                        classification,
                        points,
                        grasp_active=grasp_active,
                        payload_proximity_allowed=payload_proximity_allowed,
                        minimum_clearance_m=command.minimum_environment_clearance_m,
                    )
                    contacts.append(
                        {
                            "first": first,
                            "second": second,
                            "classification": classification,
                            "control_started": control_started,
                            "phase": controller.phase_index,
                            "phase_name": controller.phase_name,
                            "contact_points": points,
                        }
                    )
                    if visual_evidence is not None:
                        visual_evidence.record_contact(
                            step=steps,
                            classification=classification,
                            points=points,
                        )

        SimulationManager.setup_simulation(dt=1.0 / 60.0, device="cpu")
        SimulationManager.get_physics_scenes()[0].set_enabled_gpu_dynamics(False)
        motion_planner = create_cumotion_scene_planner(
            articulation=robot,
            robot_name="franka",
            robot_prim_path=ROBOT_PATH,
            tool_frame="panda_hand",
            obstacle_safety_tolerance_m=command.planning_environment_clearance_m,
            excluded_prim_paths=[str(payload_root.GetPath()), DESTINATION_PATH],
            maximum_velocities=[command.maximum_joint_velocity_radians_per_second] * 7,
            maximum_accelerations=[command.maximum_joint_acceleration_radians_per_second_squared]
            * 7,
        )
        controller = PlannedPoseTransfer(
            robot=robot,
            planner=motion_planner,
            np_module=np,
            pickup_position=[
                initial_payload[index] + command.grasp_offset_m[index] for index in range(3)
            ],
            delivery_position=delivery_position,
            retreat_staging_position=retreat_staging_position,
            orientation_staging_position=orientation_staging_position,
            approach_direction=command.approach_direction,
            approach_distance_m=command.approach_distance_m,
            source_clearance_offset_m=command.source_clearance_offset_m,
            delivery_clearance_offset_m=command.delivery_clearance_offset_m,
            grasp_entry_offset_m=command.grasp_entry_offset_m,
            post_grasp_offset_m=command.post_grasp_offset_m,
            grasp_orientation_candidates_wxyz=command.grasp_orientation_candidates_wxyz,
            limits=PlannedMotionLimits(
                physics_dt_seconds=1.0 / 60.0,
                position_tolerance_m=command.position_tolerance_m,
                orientation_tolerance_radians=command.orientation_tolerance_radians,
                maximum_joint_tracking_error_radians=command.maximum_joint_tracking_error_radians,
                stable_frames=command.stable_frames,
                waypoint_timeout_frames=command.waypoint_timeout_frames,
                gripper_dwell_frames=command.gripper_dwell_frames,
            ),
            insertion_waypoint_count=command.insertion_waypoint_count,
            delivery_waypoint_count=command.delivery_waypoint_count,
        )
        contact_subscription = get_physx_simulation_interface().subscribe_contact_report_events(
            record_contacts
        )
        if contact_subscription is None:
            raise RuntimeError("Isaac contact-report subscription was unavailable")
        app_utils.play()
        for _ in range(command.settle_frames):
            simulation_app.update()
        settled_payload, _ = rigid_pose(payload_rigid)
        if math.dist(settled_payload, payload_belief) > command.belief_tolerance_m:
            raise ValueError("continued stage diverged from the corrected Lodge payload belief")
        controller.reset_robot()
        simulation_app.update()
        visual_evidence = FrankaTransferVisualEvidence(
            manipulator_entity_id=command.manipulator_entity_id,
            payload_entity_id=command.payload_entity_id,
            robot=robot, payload_rigid=payload_rigid,
            physics_dt_seconds=1.0 / 60.0,
            maximum_steps=command.max_steps,
        )
        control_started = True
        writer.emit("progress", stage="physics", detail="Franka bound transfer started")
        placement_compensated = False
        retained_grasp_offset = None
        phase_checkpoints: list[dict[str, Any]] = []
        previous_phase = -1
        while simulation_app.is_running() and not controller.is_done():
            grasp_active = controller.grasp_active
            payload_proximity_allowed = controller.payload_proximity_allowed
            if controller.phase_index != previous_phase:
                writer.emit("progress", stage="motion", detail=controller.phase_name)
                end_effector_position, end_effector_orientation = controller.current_pose()
                phase_checkpoints.append(
                    {
                        "phase": controller.phase_index,
                        "phase_name": controller.phase_name,
                        "target_position_m": controller.current_target(),
                        "end_effector_position_m": end_effector_position,
                        "end_effector_orientation_wxyz": end_effector_orientation,
                        "payload_position_m": rigid_pose(payload_rigid)[0],
                    }
                )
                previous_phase = controller.phase_index
            if (
                controller.phase_index == controller.delivery_phase_index
                and not placement_compensated
            ):
                payload_position, _ = rigid_pose(payload_rigid)
                end_effector_position = controller.robot.get_current_state()[1][0].tolist()
                compensated_target, _ = _compensated_target_position(
                    delivery_position,
                    end_effector_position,
                    payload_position,
                )
                controller.set_delivery_position(compensated_target)
                placement_compensated = True
            entered_phase = controller.phase_index
            try:
                controller.forward()
            except CollisionFreePlanError as exc:
                if controller.reject_current_candidate(
                    outcome="planning_rejected", reason={"error": str(exc)}
                ):
                    writer.emit("progress", stage="motion", detail="Trying next grasp candidate")
                    control_started = False
                    simulation_app.update()
                    contacts.clear()
                    control_started = True
                    previous_phase = -1
                    continue
                raise safety.planning_candidate_error(
                    failure=exc,
                    controller=controller,
                    motion_planner=motion_planner,
                ) from exc
            except WaypointConvergenceError as exc:
                raise WaypointConvergenceError(
                    f"{exc}; contact_diagnostics={contact_diagnostics(contacts)}"
                ) from exc
            simulation_app.update()
            steps += 1
            visual_evidence.record_step(steps)
            if entered_phase == controller.close_phase_index < controller.phase_index:
                payload_contacts = [
                    item for item in contacts if item["classification"] == "payload_grasp"
                ]
                if not payload_contacts:
                    raise RuntimeError(
                        "Franka closed without establishing payload contact: "
                        f"{physical_grasp_state(stage, robot, payload_rigid)}"
                    )
                retained_grasp_offset = retained_offset_in_tool_frame(
                    controller.current_pose(), rigid_pose(payload_rigid)[0]
                )
            if controller.phase_index == controller.delivery_phase_index:
                if retained_grasp_offset is None:
                    raise RuntimeError("Franka reached transfer without a retained grasp reference")
                retention = retention_diagnostics(
                    retained_grasp_offset,
                    controller.current_pose(),
                    rigid_pose(payload_rigid)[0],
                    tolerance_m=command.grasp_retention_tolerance_m,
                )
                if retention["exceeds_tolerance"]:
                    raise RuntimeError(
                        "Franka lost the payload before transfer: "
                        f"retention={retention}, "
                        f"contacts={contact_diagnostics(contacts)}"
                    )
            unsafe_contacts = [
                item
                for item in contacts
                if item["control_started"]
                and item["classification"]
                in {"premature_payload_contact", "forbidden_environment_contact"}
            ]
            if unsafe_contacts:
                rejection = contact_diagnostics(unsafe_contacts, include_samples=True)
                retryable = safety.noncontact_proximity(unsafe_contacts)
                if retryable and controller.reject_current_candidate(
                    outcome="physics_rejected", reason=rejection
                ):
                    writer.emit("progress", stage="motion", detail="Trying next grasp candidate")
                    control_started = False
                    simulation_app.update()
                    contacts.clear()
                    control_started = True
                    previous_phase = -1
                    continue
                raise safety.unsafe_contact_error(
                    contacts=unsafe_contacts,
                    controller=controller,
                    stage=stage,
                    robot=robot,
                    payload_rigid=payload_rigid,
                    motion_planner=motion_planner,
                )
            if steps >= command.max_steps:
                raise safety.frame_budget_error(command.max_steps, controller, motion_planner)
        if not controller.is_done():
            raise RuntimeError("Isaac stopped before the Franka bound transfer completed")
        for _ in range(90):
            simulation_app.update()
        del contact_subscription
        final_position, final_orientation = rigid_pose(payload_rigid)
        final_error = math.dist(final_position, delivery_position)
        payload_contacts = [item for item in contacts if item["classification"] == "payload_grasp"]
        environment_proximities = [
            item for item in contacts if item["classification"] == "environment_proximity"
        ]
        forbidden = [
            item
            for item in contacts
            if item["control_started"]
            and item["classification"]
            in {"premature_payload_contact", "forbidden_environment_contact"}
        ]
        if not payload_contacts:
            raise RuntimeError(
                "Franka gripper never established reported payload contact: "
                f"final_position={final_position}, delivery_error_m={final_error}, "
                f"reported_contacts={contacts[:8]}, phase_checkpoints={phase_checkpoints}"
            )
        if forbidden:
            raise RuntimeError(
                "Franka transfer produced forbidden contacts: "
                f"{forbidden[:8]}, phase_checkpoints={phase_checkpoints}"
            )
        if final_error > command.delivery_tolerance_m:
            raise RuntimeError(
                "Franka did not deliver the payload within tolerance: "
                f"target={delivery_position}, actual={final_position}, error_m={final_error}"
            )
        observation = _world_observation(
            stage,
            prim_path=payload_path,
            entity_id=command.payload_entity_id,
            frame_entity_id=str(scene["root_frame_entity_id"]),
            observer_entity_id=command.manipulator_entity_id,
            confidence=1.0,
        )
        observation["position_m"] = final_position
        observation["orientation_quaternion_xyzw"] = final_orientation
        writer.emit("observation", observation=observation)
        outcome = visual_evidence.outcome(
            frame_entity_id=str(scene["root_frame_entity_id"]), steps=steps
        )
        app_utils.pause()
        output = export_continued_stage(stage, args.request.parent, TRANSIENT_PATHS)
        spatial_output = transfer_result.write_spatial_outcome_artifact(
            args.request.parent, outcome
        )
        writer.emit(
            "result",
            detail="Franka bound transfer completed",
            result=transfer_result.build_franka_transfer_result(
                command=command,
                reachability=reachability,
                controller=controller,
                steps=steps,
                payload_contact_reports=len(payload_contacts),
                finger_pad_material=finger_pad_material,
                forbidden_contact_reports=len(forbidden),
                environment_proximity_reports=len(environment_proximities),
                phase_checkpoints=phase_checkpoints,
                final_payload_position_m=final_position,
                final_delivery_error_m=final_error,
                isaac_version=get_version(),
                output_artifacts=[output, spatial_output],
            ),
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
