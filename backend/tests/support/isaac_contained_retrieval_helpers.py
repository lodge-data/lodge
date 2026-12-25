"""Scenario-only Lodge fixtures for the real contained retrieval gate."""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session

from backend.core.ontology.registry.relationships import create_relationship
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.ontology.operations import create_operation_type
from backend.modules.ontology.projection.contract import (
    complete_projection_run,
    projection_column_values,
    start_projection_run,
)
from backend.modules.ontology.relationship_types.crud import create_relationship_type
from backend.modules.ontology.spatial.placements import place_entity
from backend.tests.support.alert_seed_helpers import operational_facility_type
from integrations.isaac_sim.residential_scene_spec import ENTITY_SPECS

REFRIGERATOR = next(spec for spec in ENTITY_SPECS if spec.key == "refrigerator")
FRIDGE_CUP = next(spec for spec in ENTITY_SPECS if spec.key == "fridge_cup")
INITIAL_HIDDEN_CUP_BELIEF_M = (-2.3, -1.8, 0.82)
FRANKA_GRIPPER_MAX_WIDTH_M = 0.08
FRIDGE_CUP_DIMENSIONS_M = (0.0512, 0.0512, 0.0703)


def create_contained_retrieval_entities(
    session: Session,
    *,
    project: Project,
    model: Any,
    manipulator_profile: str = "vacuum",
) -> dict[str, Entity]:
    if manipulator_profile not in {"vacuum", "franka"}:
        raise ValueError("unsupported contained-retrieval manipulator profile")
    appliance_type = operational_facility_type(session, project, name="appliance")
    cup_type = operational_facility_type(session, project, name="movable_container")
    robot_type_name = "vacuum_robot" if manipulator_profile == "vacuum" else "articulated_robot"
    robot_type = operational_facility_type(session, project, name=robot_type_name)
    sensor_type = operational_facility_type(session, project, name="sensor")
    surface_type = operational_facility_type(session, project, name="surface")
    appliance_type.operational_config = {
        "enabled": True,
        "initial_state": "closed",
        "states": [
            {"name": "closed", "display_name": "Closed"},
            {"name": "opening", "display_name": "Opening"},
            {"name": "open", "display_name": "Open"},
        ],
    }
    for definition in (robot_type, sensor_type):
        definition.operational_config = {
            "enabled": True,
            "initial_state": "available",
            "states": [
                {"name": "available", "display_name": "Available"},
                {"name": "reserved", "display_name": "Reserved"},
            ],
        }
    session.add_all([appliance_type, cup_type, robot_type, sensor_type, surface_type])
    session.flush()
    create_relationship_type(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="contained_by",
        display_name="Contained by",
        from_entity_type="movable_container",
        to_entity_type="appliance",
        cardinality="many_to_one",
        created_by=project.owner_id,
    )
    setup_run, envelope = start_projection_run(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.ENTITY,
        source_asset_id=uuid.uuid4(),
        trigger_kind="test",
        projector_id="real_isaac_contained_retrieval_fixture",
        write_scope="test:real_isaac_contained_retrieval",
    )

    def create(
        entity_type: str,
        name: str,
        *,
        position: tuple[float, float, float],
        dimensions: tuple[float, float, float],
        properties: dict[str, Any] | None = None,
        entity_id: str | None = None,
        orientation_degrees: tuple[float, float, float] | None = None,
    ) -> Entity:
        entity = Entity(
            id=uuid.UUID(entity_id) if entity_id else uuid.uuid4(),
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type=entity_type,
            canonical_name=name,
            aliases=[name],
            properties=properties or {},
            **projection_column_values(envelope),
        )
        session.add(entity)
        session.flush()
        place_entity(
            session,
            model=model,
            entity=entity,
            x_m=position[0],
            y_m=position[1],
            z_m=position[2],
            observed_at=None,
            projection_envelope=envelope,
            dimensions_m=dimensions,
            orientation_degrees=orientation_degrees,
        )
        return entity

    entities = {
        "refrigerator": create(
            "appliance",
            "Residential articulated appliance",
            position=REFRIGERATOR.position_m,
            dimensions=(0.736, 0.907, 1.73),
            properties={"physical_capabilities": ["articulate"]},
            entity_id=REFRIGERATOR.entity_id,
            orientation_degrees=(0.0, 0.0, REFRIGERATOR.rotation_z_degrees),
        ),
        "cup": create(
            "movable_container",
            "Contained cup",
            position=INITIAL_HIDDEN_CUP_BELIEF_M,
            dimensions=FRIDGE_CUP_DIMENSIONS_M,
            entity_id=FRIDGE_CUP.entity_id,
        ),
        "tool": create(
            robot_type_name,
            "Vacuum retrieval tool" if manipulator_profile == "vacuum" else "Franka manipulator",
            position=(
                -1.6 if manipulator_profile == "vacuum" else -2.3,
                -2.3 if manipulator_profile == "vacuum" else -1.15,
                1.15 if manipulator_profile == "vacuum" else 1.2,
            ),
            dimensions=(0.08, 0.08, 0.08) if manipulator_profile == "vacuum" else (0.6, 0.6, 1.2),
            properties={
                "physical_capabilities": [
                    "articulate",
                    "observe",
                    "vacuum_grasp" if manipulator_profile == "vacuum" else "parallel_grasp",
                    "transport",
                ]
            },
            orientation_degrees=(0.0, 0.0, -90.0) if manipulator_profile == "franka" else None,
        ),
        "destination": create(
            "surface",
            "Delivery tray",
            position=(-1.8, -1.45, 0.85) if manipulator_profile == "franka" else (-1.4, -1.8, 0.6),
            dimensions=(0.25, 0.25, 0.05),
        ),
        "observer_primary": create(
            "sensor",
            "Primary fixed observer",
            position=(-2.45, -1.15, 1.5),
            dimensions=(0.08, 0.08, 0.08),
            properties={"physical_capabilities": ["observe", "resolve_identity"]},
        ),
        "observer_secondary": create(
            "sensor",
            "Secondary fixed observer",
            position=(-2.47, -1.25, 1.4),
            dimensions=(0.08, 0.08, 0.08),
            properties={"physical_capabilities": ["observe", "resolve_identity"]},
        ),
    }
    create_relationship(
        session,
        project.id,
        entities["cup"].id,
        entities["refrigerator"].id,
        "contained_by",
        {"source": "initial_world_model"},
        projection_envelope=envelope,
    )
    complete_projection_run(session, setup_run)
    return entities


def fixed_sensor(index: int, *, seed: int) -> dict[str, Any]:
    return {
        "observer_role": "observers",
        "observer_index": index,
        "local_forward": [0.0, -1.0, 0.0],
        "field_of_view_degrees": 120.0,
        "max_range_m": 3.0,
        "sample_interval_frames": 10,
        "confidence": 0.94 if index == 0 else 0.89,
        "measurement_model": {
            "seed": seed,
            "dropout_probability": 0.0,
            "position_noise_max_m": 0.005,
        },
    }


def create_open_operation(
    session: Session,
    *,
    project: Project,
    actor_id: uuid.UUID,
    model_id: uuid.UUID,
    entities: dict[str, Entity],
):
    return create_operation_type(
        session,
        project=project,
        name="open_and_observe_contained_payload",
        display_name="Open and observe contained payload",
        target_entity_type="appliance",
        allowed_source_states=["closed"],
        approval_policy={"requires_approval": False, "allow_auto_execute": True},
        parameter_schema={
            "type": "object",
            "required": ["physics_scene_file_id"],
            "properties": {"physics_scene_file_id": {"type": "string", "format": "uuid"}},
        },
        execution_adapter="resource_task",
        adapter_config={
            "roles": [
                {"name": "articulation", "entity_refs": ["target"]},
                {"name": "payload", "entity_refs": [f"entity:{entities['cup'].id}"]},
                {
                    "name": "opener",
                    "selector": {
                        "entity_types": [entities["tool"].entity_type],
                        "capability_property": "physical_capabilities",
                        "required_capabilities": ["articulate"],
                        "count": 1,
                    },
                    "required_states": ["available"],
                    "reservation": {
                        "state": "reserved",
                        "on_success": "available",
                        "on_failure": "available",
                        "on_cancel": "available",
                    },
                },
                {
                    "name": "observers",
                    "selector": {
                        "entity_types": ["sensor"],
                        "capability_property": "physical_capabilities",
                        "required_capabilities": ["observe", "resolve_identity"],
                        "count": 2,
                    },
                    "required_states": ["available"],
                },
            ],
            "driver": "external_task",
            "endpoint_id": "real-isaac-contained",
            "task_type": "isaac.articulation.command.v1",
            "site_model_id": str(model_id),
            "task_timeout_seconds": 1_800,
            "poll_interval_seconds": 0.5,
            "target_executing_state": "opening",
            "target_succeeded_state": "open",
            "target_failed_state": "closed",
            "target_cancelled_state": "closed",
            "task_parameters": {
                "joint_type": "PhysicsRevoluteJoint",
                "joint_axis": "Z",
                "joint_ordinal": 1,
                "target_position": -110.0,
                "additional_joint_commands": [
                    {
                        "joint_type": "PhysicsRevoluteJoint",
                        "joint_axis": "Z",
                        "joint_ordinal": 0,
                        "target_position": 110.0,
                    }
                ],
                "drive_stiffness": 10_000.0,
                "drive_damping": 1_000.0,
                "drive_max_force": 10_000.0,
                "settle_frames": 300,
                "observation_frames": 60,
                "emit_continued_stage": True,
                "line_of_sight_sensor": [fixed_sensor(0, seed=1701), fixed_sensor(1, seed=2903)],
            },
            "observation_requirements": [
                {
                    "observed_role": "payload",
                    "observer_role": "observers",
                    "minimum_observations_per_entity": 2,
                    "minimum_distinct_observers": 2,
                    "allow_ambiguous_identity": False,
                }
            ],
            "input_artifacts": [
                {
                    "name": "physics_scene.usda",
                    "parameter": "physics_scene_file_id",
                    "content_types": ["model/vnd.usda"],
                }
            ],
        },
        actor_id=actor_id,
    )


def create_retrieval_operation(
    session: Session,
    *,
    project: Project,
    actor_id: uuid.UUID,
    model_id: uuid.UUID,
    entities: dict[str, Entity],
    transfer_profile: str = "vacuum",
):
    if transfer_profile not in {"vacuum", "franka"}:
        raise ValueError("unsupported contained-retrieval transfer profile")
    actor_role = "vacuum_tool" if transfer_profile == "vacuum" else "manipulator"
    task_type = (
        "isaac.vacuum.transfer.v1"
        if transfer_profile == "vacuum"
        else "isaac.franka.bound_transfer.v1"
    )
    task_parameters = (
        {
            "articulation_settle_frames": 300,
            "approach_frames": 120,
            "transfer_frames": 180,
            "release_settle_frames": 90,
            "belief_tolerance_m": 0.1,
            "delivery_tolerance_m": 0.08,
        }
        if transfer_profile == "vacuum"
        else {
            "settle_frames": 300,
            "max_steps": 10_000,
            "belief_tolerance_m": 0.1,
            "delivery_tolerance_m": 0.1,
            "maximum_reach_m": 0.85,
            "minimum_environment_clearance_m": 0.02,
            "collision_model_uncertainty_m": 0.01,
            "retreat_staging_offset_m": [0.0, 0.5, 0.5],
            "orientation_staging_offset_m": [0.0, 0.55, 0.2],
            "approach_direction": [0.0, 1.0, 0.0],
            "approach_distance_m": 0.44,
            "source_clearance_offset_m": [0.0, 0.0, 0.65],
            "delivery_clearance_offset_m": [0.0, 0.0, 0.15],
            "grasp_entry_offset_m": [0.0, 0.03, 0.0],
            "post_grasp_offset_m": [0.0, 0.0, 0.08],
            "grasp_offset_m": [0.0, 0.1, 0.09],
            "grasp_retention_tolerance_m": 0.03,
            "grasp_orientation_candidates_wxyz": [
                [0.5, 0.5, -0.5, 0.5],
            ],
            "position_tolerance_m": 0.015,
            "orientation_tolerance_radians": 0.08,
            "maximum_joint_tracking_error_radians": 0.1,
            "maximum_joint_velocity_radians_per_second": 0.25,
            "maximum_joint_acceleration_radians_per_second_squared": 0.5,
            "insertion_waypoint_count": 8,
            "delivery_waypoint_count": 8,
            "stable_frames": 12,
            "waypoint_timeout_frames": 1_200,
            "gripper_dwell_frames": 90,
        }
    )
    return create_operation_type(
        session,
        project=project,
        name=f"{transfer_profile}_retrieve_contained_payload",
        display_name=f"{transfer_profile.title()} retrieve contained payload",
        target_entity_type=entities["tool"].entity_type,
        allowed_source_states=["available"],
        approval_policy={"requires_approval": False, "allow_auto_execute": True},
        parameter_schema={
            "type": "object",
            "required": [
                "physics_scene_file_id",
                "payload_entity_id",
                "container_entity_id",
            ],
            "properties": {
                "physics_scene_file_id": {"type": "string", "format": "uuid"},
                "payload_entity_id": {"type": "string", "format": "uuid"},
                "container_entity_id": {"type": "string", "format": "uuid"},
            },
        },
        execution_adapter="resource_task",
        effect_schema={
            "version": 1,
            "effects": [
                {
                    "kind": "delete_relationship",
                    "relationship_type": "contained_by",
                    "from_ref": "param:payload_entity_id",
                    "to_ref": "param:container_entity_id",
                }
            ],
        },
        adapter_config={
            "roles": [
                {
                    "name": actor_role,
                    "entity_refs": ["target"],
                    "required_states": ["available"],
                    "reservation": {
                        "state": "reserved",
                        "on_success": "available",
                        "on_failure": "available",
                        "on_cancel": "available",
                    },
                },
                {"name": "payload", "entity_refs": [f"entity:{entities['cup'].id}"]},
                {
                    "name": "destination",
                    "entity_refs": [f"entity:{entities['destination'].id}"],
                },
            ],
            "driver": "external_task",
            "endpoint_id": "real-isaac-contained",
            "task_type": task_type,
            "site_model_id": str(model_id),
            "task_timeout_seconds": 1_800,
            "poll_interval_seconds": 0.5,
            "task_parameters": task_parameters,
            **(
                {
                    "result_metric_requirements": [
                        {
                            "name": "goal_error_m",
                            "display_name": "Final delivery error",
                            "unit": "m",
                            "maximum": 0.1,
                        },
                        {
                            "name": "duration_seconds",
                            "display_name": "Execution time",
                            "unit": "s",
                            "maximum": 180.0,
                        },
                        {
                            "name": "forbidden_contact_count",
                            "display_name": "Forbidden contacts",
                            "unit": "count",
                            "maximum": 0,
                        },
                    ]
                }
                if transfer_profile == "franka"
                else {}
            ),
            "observation_requirements": [
                {
                    "observed_role": "payload",
                    "observer_role": actor_role,
                    "minimum_observations_per_entity": 1,
                    "minimum_distinct_observers": 1,
                    "allow_ambiguous_identity": False,
                }
            ],
            "input_artifacts": [
                {
                    "name": "physics_scene.usda",
                    "parameter": "physics_scene_file_id",
                    "content_types": ["model/vnd.usda"],
                }
            ],
        },
        actor_id=actor_id,
    )


__all__ = [
    "FRIDGE_CUP",
    "REFRIGERATOR",
    "create_contained_retrieval_entities",
    "create_open_operation",
    "create_retrieval_operation",
]
