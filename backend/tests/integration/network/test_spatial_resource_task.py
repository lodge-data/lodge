from __future__ import annotations

import uuid

from sqlmodel import Session, col, select

from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.core.ontology.registry.core import create_entity
from backend.models.base import utcnow
from backend.models.knowledge.entities import EntityRelationship
from backend.models.knowledge.ontology_operations import (
    OntologyObjectState,
    OntologyObjectStateTransition,
)
from backend.models.knowledge.site_models import SpatialFrameTransform, SpatialWorldSnapshot
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.ontology.operations import (
    create_operation_run,
    create_operation_type,
    execute_operation_run,
)
from backend.modules.ontology.operations.resource_task import execute_resource_task
from backend.modules.ontology.projection.contract import (
    complete_projection_run,
    projection_column_values,
    start_projection_run,
)
from backend.modules.ontology.spatial.placements import place_entity
from backend.modules.ontology.spatial.snapshot_integrity import verify_spatial_world_snapshot
from backend.tests.support.alert_seed_helpers import operational_facility_type
from backend.tests.integration.network.test_spatial_placements import _ready_room_model


def test_spatial_resource_task_moves_ontology_entities_and_records_lifecycle(
    db_session: Session, project: Project, admin_user, monkeypatch
) -> None:
    room, model = _ready_room_model(db_session, project)
    robot_type = operational_facility_type(db_session, project, name="mobile_robot")
    robot_type.operational_config = {
        "enabled": True,
        "initial_state": "available",
        "states": [
            {"name": "available", "display_name": "Available"},
            {"name": "delivering", "display_name": "Delivering"},
            {"name": "failed", "display_name": "Failed", "terminal": True},
            {"name": "cancelled", "display_name": "Cancelled", "terminal": True},
        ],
    }
    db_session.add(robot_type)
    projection_run, envelope = start_projection_run(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.ENTITY,
        source_asset_id=uuid.uuid4(),
        trigger_kind="test",
        projector_id="test_spatial_task",
        write_scope="test:spatial_task",
    )
    robot = create_entity(
        db_session,
        project.id,
        "mobile_robot",
        "Delivery rover",
        properties={"availability": "available", "capabilities": ["navigate", "carry"]},
        projection_envelope=envelope,
    )
    drink = create_entity(
        db_session,
        project.id,
        "drink",
        "Water bottle",
        projection_envelope=envelope,
    )
    destination = create_entity(
        db_session,
        project.id,
        "furniture",
        "Desk",
        projection_envelope=envelope,
    )
    for entity, position, dimensions in (
        (robot, (-2.0, -1.0, 0.18), (0.45, 0.35, 0.36)),
        (drink, (0.0, 0.0, 0.5), (0.08, 0.08, 0.24)),
        (destination, (2.0, 1.0, 0.4), (1.2, 0.7, 0.8)),
    ):
        place_entity(
            db_session,
            model=model,
            entity=entity,
            x_m=position[0],
            y_m=position[1],
            z_m=position[2],
            observed_at=None,
            projection_envelope=envelope,
            dimensions_m=dimensions,
        )
    for relationship_type, endpoint in (
        ("assigned_item", drink),
        ("delivery_destination", destination),
    ):
        db_session.add(
            EntityRelationship(
                tenant_id=project.tenant_id,
                project_id=project.id,
                from_entity_id=robot.id,
                to_entity_id=endpoint.id,
                relationship_type=relationship_type,
                **projection_column_values(envelope),
            )
        )
    complete_projection_run(db_session, projection_run)
    operation = create_operation_type(
        db_session,
        project=project,
        name="deliver_assigned_item",
        display_name="Deliver assigned item",
        target_entity_type="mobile_robot",
        allowed_source_states=["available"],
        approval_policy={"requires_approval": False, "allow_auto_execute": True},
        execution_adapter="resource_task",
        adapter_config={
            "roles": [
                {"name": "carrier", "entity_refs": ["target"]},
                {"name": "payload", "entity_refs": ["linked:assigned_item"]},
                {
                    "name": "dropoff",
                    "entity_refs": ["linked:delivery_destination"],
                },
            ],
            "driver": "spatial_simulation",
            "site_model_id": str(model.id),
            "resource_role": "carrier",
            "item_role": "payload",
            "destination_role": "dropoff",
            "duration_seconds": 30,
            "samples_per_leg": 4,
            "target_executing_state": "delivering",
            "target_succeeded_state": "available",
            "target_failed_state": "failed",
            "target_cancelled_state": "cancelled",
        },
        actor_id=admin_user.id,
    )
    run = create_operation_run(
        db_session,
        operation_type=operation,
        target_entity=robot,
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    monkeypatch.setattr(
        "backend.modules.ontology.operations.worker_dispatch.schedule_operation_worker",
        lambda *_args, **_kwargs: None,
    )
    execute_operation_run(
        db_session,
        run=run,
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    execute_resource_task(db_session, run_id=run.id)

    db_session.refresh(run)
    assert run.status == "succeeded", run.error
    state = db_session.exec(
        select(OntologyObjectState).where(OntologyObjectState.entity_id == robot.id)
    ).one()
    transitions = list(
        db_session.exec(
            select(OntologyObjectStateTransition)
            .where(OntologyObjectStateTransition.entity_id == robot.id)
            .order_by(col(OntologyObjectStateTransition.entered_at))
        ).all()
    )
    transforms = list(
        db_session.exec(
            select(SpatialFrameTransform).where(
                SpatialFrameTransform.projection_run_id
                == uuid.UUID(run.result["resource_task"]["spatial_simulation"]["projection_run_id"])
            )
        ).all()
    )
    snapshot = db_session.get(
        SpatialWorldSnapshot,
        uuid.UUID(run.result["resource_task"]["spatial_simulation"]["world_snapshot_id"]),
    )

    assert snapshot is not None
    assert snapshot.source_operation_run_id == run.id
    assert snapshot.content_hash == run.result["resource_task"]["spatial_simulation"][
        "world_snapshot_hash"
    ]
    assert verify_spatial_world_snapshot(snapshot)
    assert state.state == "available"
    assert [transition.to_state for transition in transitions] == [
        "available",
        "delivering",
        "available",
    ]
    assert run.result["resource_task"]["spatial_simulation"]["simulation_kind"] == "kinematic"
    assert all(
        waypoint[2] >= 0
        for waypoint in run.result["resource_task"]["spatial_simulation"]["waypoints_m"]
    )
    assert len(transforms) == 9
    delivered = max(
        (row for row in transforms if row.child_entity_id == drink.id),
        key=lambda row: row.observed_at,
    )
    assert delivered.parent_entity_id == room.id

    cancelled_run = create_operation_run(
        db_session,
        operation_type=operation,
        target_entity=robot,
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    execute_operation_run(
        db_session,
        run=cancelled_run,
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    cancelled_run.cancel_requested_at = utcnow()
    db_session.add(cancelled_run)
    db_session.flush()
    execute_resource_task(db_session, run_id=cancelled_run.id)

    db_session.refresh(cancelled_run)
    db_session.refresh(state)
    assert cancelled_run.status == "cancelled"
    assert state.state == "cancelled"
    assert (
        db_session.exec(
            select(SpatialFrameTransform).where(
                SpatialFrameTransform.projector_id == "resource_task:spatial_simulation",
                SpatialFrameTransform.projection_run_id
                != uuid.UUID(
                    run.result["resource_task"]["spatial_simulation"]["projection_run_id"]
                ),
            )
        ).first()
        is None
    )
