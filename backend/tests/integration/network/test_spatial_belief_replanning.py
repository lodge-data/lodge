from __future__ import annotations

import uuid
from datetime import timedelta

import pytest
from sqlmodel import Session, select

from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.core.ontology.registry.core import create_entity
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.knowledge.site_models import SpatialWorldSnapshot
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.ontology.operations import create_operation_run, create_operation_type
from backend.modules.ontology.operations.resource_task_spatial import execute_spatial_simulation
from backend.modules.ontology.projection.contract import (
    complete_projection_run,
    start_projection_run,
)
from backend.modules.ontology.spatial.placements import (
    SpatialObservation,
    place_entity,
    project_spatial_observations,
)
from backend.modules.ontology.spatial.snapshot_integrity import verify_spatial_world_snapshot
from backend.modules.ontology.spatial.snapshots import capture_spatial_world_snapshot
from backend.tests.support.alert_seed_helpers import operational_facility_type
from backend.tests.integration.network.test_spatial_placements import _ready_room_model


def _snapshot_position(snapshot: SpatialWorldSnapshot, entity_id: uuid.UUID) -> list[float]:
    entity = next(row for row in snapshot.snapshot["entities"] if row["id"] == str(entity_id))
    return entity["frame"]["position_m"]


def test_sensor_correction_changes_the_next_snapshot_and_pickup_plan(
    db_session: Session,
    project: Project,
    admin_user,
) -> None:
    room, model = _ready_room_model(db_session, project)
    operational_facility_type(db_session, project, name="mobile_robot")
    setup_run, setup_envelope = start_projection_run(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.ENTITY,
        source_asset_id=uuid.uuid4(),
        trigger_kind="test",
        projector_id="belief_replanning_fixture",
        write_scope="test:belief_replanning",
    )
    robot = create_entity(
        db_session,
        project.id,
        "mobile_robot",
        "Belief-driven rover",
        projection_envelope=setup_envelope,
    )
    item = create_entity(
        db_session,
        project.id,
        "object",
        "Tracked workpiece",
        projection_envelope=setup_envelope,
    )
    destination = create_entity(
        db_session,
        project.id,
        "surface",
        "Assembly surface",
        projection_envelope=setup_envelope,
    )
    for entity, position, dimensions in (
        (robot, (-2.0, -1.0, 0.2), (0.45, 0.35, 0.4)),
        (item, (0.0, 0.0, 0.5), (0.1, 0.1, 0.1)),
        (destination, (2.0, 1.0, 0.4), (1.0, 0.8, 0.8)),
    ):
        place_entity(
            db_session,
            model=model,
            entity=entity,
            x_m=position[0],
            y_m=position[1],
            z_m=position[2],
            observed_at=None,
            dimensions_m=dimensions,
            projection_envelope=setup_envelope,
        )
    complete_projection_run(db_session, setup_run)
    before = capture_spatial_world_snapshot(
        db_session,
        model=model,
        captured_by=admin_user.id,
        label="Before sensor correction",
    )

    operation = create_operation_type(
        db_session,
        project=project,
        name="belief_driven_delivery",
        display_name="Belief-driven delivery",
        target_entity_type="mobile_robot",
        approval_policy={"requires_approval": False, "allow_auto_execute": True},
        execution_adapter="resource_task",
        adapter_config={
            "roles": [
                {"name": "carrier", "entity_refs": ["target"]},
                {"name": "payload", "entity_refs": [f"entity:{item.id}"]},
                {"name": "dropoff", "entity_refs": [f"entity:{destination.id}"]},
            ],
            "driver": "spatial_simulation",
            "site_model_id": str(model.id),
            "resource_role": "carrier",
            "item_role": "payload",
            "destination_role": "dropoff",
        },
        actor_id=admin_user.id,
    )
    sensor_run = create_operation_run(
        db_session,
        operation_type=operation,
        target_entity=robot,
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    observed_at = before.captured_at + timedelta(microseconds=1)
    corrected_position = (1.25, -0.75, 0.5)
    assert (
        project_spatial_observations(
            db_session,
            project_id=project.id,
            source_asset_id=sensor_run.id,
            source_asset_kind=AssetKind.ONTOLOGY_OPERATION,
            trigger_kind="external_task_observation",
            site_model_id=model.id,
            projection_metadata={"world_snapshot_id": str(before.id)},
            observations=[
                SpatialObservation(
                    entity_id=item.id,
                    frame_entity_id=room.id,
                    x_m=corrected_position[0],
                    y_m=corrected_position[1],
                    z_m=corrected_position[2],
                    observed_at=observed_at,
                    confidence=0.92,
                )
            ],
            actor_id=admin_user.id,
            projector_id="resource_task:external_task",
        )
        == 1
    )
    sensor_run.status = "succeeded"
    sensor_run.result = {"observation_count": 1}
    db_session.add(sensor_run)
    db_session.flush()

    planner_run = create_operation_run(
        db_session,
        operation_type=operation,
        target_entity=robot,
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    result = execute_spatial_simulation(
        db_session,
        run=planner_run,
        roles={
            "carrier": (robot,),
            "payload": (item,),
            "dropoff": (destination,),
        },
        config={
            **operation.adapter_config,
            "duration_seconds": 30,
            "samples_per_leg": 4,
            "carry_height_m": 0.3,
        },
    )
    after = db_session.get(SpatialWorldSnapshot, uuid.UUID(result["world_snapshot_id"]))

    assert after is not None
    assert verify_spatial_world_snapshot(before)
    assert verify_spatial_world_snapshot(after)
    assert before.content_hash != after.content_hash
    assert _snapshot_position(before, item.id) == pytest.approx([0.0, 0.0, 0.5])
    assert _snapshot_position(after, item.id) == pytest.approx(corrected_position)
    assert result["waypoints_m"][1] == pytest.approx([1.25, -0.75, 0.2])
    sensor_projection = db_session.exec(
        select(OntologyProjectionRun).where(OntologyProjectionRun.source_asset_id == sensor_run.id)
    ).one()
    assert sensor_projection.source_asset_kind == AssetKind.ONTOLOGY_OPERATION.value
    assert sensor_projection.trigger_kind == "external_task_observation"
    assert sensor_projection.projector_id == "resource_task:external_task"
    assert sensor_projection.metadata_json["world_snapshot_id"] == str(before.id)
    assert sensor_projection.metadata_json["transforms"] == 1
