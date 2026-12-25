"""Seed and verify a sensor-to-simulation fridge retrieval world."""

from __future__ import annotations

import argparse
import json
import uuid
from datetime import timedelta

from sqlmodel import Session, col, select

import backend.modules.ontology  # noqa: F401
from backend.core.ontology.branch_scope import branch_scope_clause
from backend.core.ontology.registry.core import create_entity
from backend.core.ontology.registry.relationships import create_relationship
from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operations import OntologyOperationTypeDefinition
from backend.models.knowledge.site_models import SiteModelVersion
from backend.models.projects.projects import Project
from backend.models.registry import register_models
from backend.modules.assets import AssetKind
from backend.modules.ontology.hive.evidence import hive_entities_by_key
from backend.modules.ontology.hive.observations import HiveObservation, ingest_hive_observations
from backend.modules.ontology.hive.resolver import Detection, HiveResolver
from backend.modules.ontology.operations import create_operation_type, update_operation_type
from backend.modules.ontology.projection.contract import (
    REVIEW_STATUS_MANUAL_ASSERTED,
    complete_projection_run,
    start_projection_run,
)
from backend.modules.ontology.spatial.placements import place_entity
from backend.modules.ontology.spatial.snapshot_integrity import verify_spatial_world_snapshot
from backend.modules.ontology.spatial.snapshots import capture_spatial_world_snapshot
from backend.scripts.ontology.ontology_cli_db import create_ontology_cli_engine
from backend.scripts.seeds.seed_spatial_delivery_demo import (
    _ensure_entity_type,
    _ensure_relationship_type,
)
from backend.scripts.seeds.seed_spatial_room_demo import _model, _placed_entities, _room

CUP_KEY = "fridge-acceptance-cup-001"
ROBOT_NAME = "Virtual kitchen mobile manipulator"
FRIDGE_NAME = "Kitchen refrigerator"
DESTINATION_NAME = "Workspace delivery table"
OPERATION_NAME = "retrieve_observed_object"


def _entity(
    session: Session,
    project: Project,
    *,
    name: str,
    entity_type: str,
) -> Entity | None:
    return session.exec(
        select(Entity)
        .where(col(Entity.project_id) == project.id)
        .where(col(Entity.canonical_name) == name)
        .where(col(Entity.entity_type) == entity_type)
        .where(branch_scope_clause(Entity))
        .where(col(Entity.archived_at).is_(None))
    ).first()


def seed_fridge_world_acceptance(
    session: Session,
    project: Project,
    *,
    room: Entity | None = None,
    model: SiteModelVersion | None = None,
) -> dict[str, object]:
    """Join real-observation contracts to a virtual retrieval task.

    The names and measurements are fixture data. Identity, geometry, frame
    parenting, role resolution, snapshotting and execution all use the normal
    configurable ontology paths.
    """

    using_demo_world = room is None and model is None
    room = room or _room(session, project)
    model = model or _model(session, project, room)
    if model.status != "ready" or model.facility_entity_id != room.id:
        raise ValueError("fridge acceptance requires a ready model rooted at the supplied room")
    if room.project_id != project.id or model.project_id != project.id:
        raise ValueError("fridge acceptance world must belong to the selected project")
    if room.project_branch_id != model.project_branch_id:
        raise ValueError("fridge acceptance room and model must share a branch")
    if using_demo_world:
        _placed_entities(session, project, room, model)

    for name, display_name, operational in (
        ("room", "Room", False),
        ("appliance", "Appliance", False),
        ("furniture", "Furniture", False),
        ("mobile_robot", "Mobile robot", True),
    ):
        _ensure_entity_type(
            session,
            project,
            name=name,
            display_name=display_name,
            operational=operational,
        )

    source_id = uuid.uuid4()
    projection_run, envelope = start_projection_run(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.ENTITY,
        source_asset_id=source_id,
        trigger_kind="fridge_world_acceptance",
        projector_id="fridge_world_acceptance",
        write_scope=f"fridge_world_acceptance:{model.id}",
        actor_id=project.owner_id,
        confidence=1.0,
        review_status=REVIEW_STATUS_MANUAL_ASSERTED,
        metadata={"site_model_id": str(model.id)},
    )
    robot = _entity(
        session,
        project,
        name=ROBOT_NAME,
        entity_type="mobile_robot",
    ) or create_entity(
        session,
        project.id,
        "mobile_robot",
        ROBOT_NAME,
        properties={
            "availability": "available",
            "capabilities": ["navigate", "carry", "deliver"],
            "payload_capacity_kg": 2.0,
            "source_class": "simulated",
        },
        projection_envelope=envelope,
    )
    fridge = _entity(
        session,
        project,
        name=FRIDGE_NAME,
        entity_type="appliance",
    ) or create_entity(
        session,
        project.id,
        "appliance",
        FRIDGE_NAME,
        properties={"kind": "refrigerator", "source_class": "scanned"},
        projection_envelope=envelope,
    )
    destination = _entity(
        session,
        project,
        name=DESTINATION_NAME,
        entity_type="furniture",
    ) or create_entity(
        session,
        project.id,
        "furniture",
        DESTINATION_NAME,
        properties={"kind": "table", "source_class": "scanned"},
        projection_envelope=envelope,
    )
    for entity, position, dimensions in (
        (robot, (-2.25, -1.35, 0.24), (0.5, 0.4, 0.48)),
        (fridge, (2.35, 1.55, 0.9), (0.9, 0.75, 1.8)),
        (destination, (-1.25, 1.4, 0.38), (1.2, 0.7, 0.76)),
    ):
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
        )
    complete_projection_run(
        session,
        projection_run,
        metadata={
            "robot_entity_id": str(robot.id),
            "fridge_entity_id": str(fridge.id),
            "destination_entity_id": str(destination.id),
        },
    )

    first_seen = utcnow() - timedelta(minutes=2)
    placed_in_fridge = first_seen + timedelta(minutes=1)
    resolver = HiveResolver(key_factory=lambda _detection, _counter: CUP_KEY)
    first_resolution = resolver.resolve(
        Detection(
            observer="kitchen-camera",
            local_id="kitchen-camera/t/11",
            object_class="cup",
            x=320,
            y=240,
            confidence=0.98,
            observed_at=first_seen,
            extent=90,
            place="kitchen",
        )
    )
    second_resolution = resolver.resolve(
        Detection(
            observer="kitchen-camera",
            local_id="kitchen-camera/t/42",
            object_class="cup",
            x=350,
            y=250,
            confidence=0.96,
            observed_at=placed_in_fridge,
            extent=88,
            place="kitchen",
        )
    )
    if second_resolution.entity_key != first_resolution.entity_key:
        raise RuntimeError("acceptance resolver duplicated the tracked cup")

    first_batch = ingest_hive_observations(
        session,
        project_id=project.id,
        actor_id=project.owner_id,
        observations=[
            HiveObservation(
                entity_key=first_resolution.entity_key,
                observer="kitchen-camera",
                observed_at=first_seen,
                object_class="cup",
                x=320,
                y=240,
                confidence=0.98,
                local_id="kitchen-camera/t/11",
                label="Marked kitchen cup",
                resolution_reason=first_resolution.reason,
                resolution_is_new=first_resolution.is_new,
                extent_px=72,
                place="kitchen",
                device="fixed RGB-D camera",
                detector="fixture calibrated detector",
                spatial_frame_entity_id=room.id,
                local_x_m=0.45,
                local_y_m=-0.15,
                local_z_m=0.92,
                width_m=0.09,
                depth_m=0.09,
                height_m=0.12,
            )
        ],
    )
    second_batch = ingest_hive_observations(
        session,
        project_id=project.id,
        actor_id=project.owner_id,
        observations=[
            HiveObservation(
                entity_key=second_resolution.entity_key,
                observer="kitchen-camera",
                observed_at=placed_in_fridge,
                object_class="cup",
                x=350,
                y=250,
                confidence=0.96,
                local_id="kitchen-camera/t/42",
                label="Marked kitchen cup",
                resolution_reason=second_resolution.reason,
                resolution_is_new=second_resolution.is_new,
                extent_px=88,
                place="kitchen",
                device="fixed RGB-D camera",
                detector="fixture calibrated detector",
                spatial_frame_entity_id=fridge.id,
                local_x_m=0.0,
                local_y_m=0.0,
                local_z_m=0.15,
                width_m=0.09,
                depth_m=0.09,
                height_m=0.12,
            )
        ],
    )
    cup = hive_entities_by_key(session, project_id=project.id).get(CUP_KEY)
    if cup is None:
        raise RuntimeError("mapped cup identity did not materialize")

    _ensure_relationship_type(
        session,
        project,
        name="task_payload",
        display_name="Task payload",
        to_entity_type=cup.entity_type,
    )
    _ensure_relationship_type(
        session,
        project,
        name="task_destination",
        display_name="Task destination",
        to_entity_type=destination.entity_type,
    )
    assignment_run, assignment_envelope = start_projection_run(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.ENTITY,
        source_asset_id=robot.id,
        trigger_kind="fridge_world_task_assignment",
        projector_id="fridge_world_task_assignment",
        write_scope=f"fridge_world_task_assignment:{robot.id}",
        actor_id=project.owner_id,
        confidence=1.0,
        review_status=REVIEW_STATUS_MANUAL_ASSERTED,
    )
    create_relationship(
        session,
        project.id,
        robot.id,
        cup.id,
        "task_payload",
        projection_envelope=assignment_envelope,
    )
    create_relationship(
        session,
        project.id,
        robot.id,
        destination.id,
        "task_destination",
        projection_envelope=assignment_envelope,
    )
    complete_projection_run(session, assignment_run)

    config = {
        "roles": [
            {"name": "carrier", "entity_refs": ["target"]},
            {"name": "payload", "entity_refs": ["linked:task_payload"]},
            {"name": "dropoff", "entity_refs": ["linked:task_destination"]},
        ],
        "driver": "spatial_simulation",
        "site_model_id": str(model.id),
        "resource_role": "carrier",
        "item_role": "payload",
        "destination_role": "dropoff",
        "duration_seconds": 30,
        "samples_per_leg": 12,
        "carry_height_m": 0.33,
        "delivery_offset_m": [0.0, -0.65, 0.5],
        "target_executing_state": "delivering",
        "target_succeeded_state": "available",
        "target_failed_state": "failed",
        "target_cancelled_state": "cancelled",
    }
    operation = session.exec(
        select(OntologyOperationTypeDefinition)
        .where(OntologyOperationTypeDefinition.project_id == project.id)
        .where(OntologyOperationTypeDefinition.name == OPERATION_NAME)
        .where(OntologyOperationTypeDefinition.status == "active")
        .where(branch_scope_clause(OntologyOperationTypeDefinition))
    ).first()
    if operation is None:
        operation = create_operation_type(
            session,
            project=project,
            name=OPERATION_NAME,
            display_name="Retrieve observed object",
            description=(
                "Retrieve the configured observed payload from its current frame and "
                "deliver it to the configured destination."
            ),
            target_entity_type=robot.entity_type,
            allowed_source_states=["available"],
            approval_policy={"requires_approval": False, "allow_auto_execute": True},
            side_effect_kind="external",
            execution_adapter="resource_task",
            adapter_config=config,
            actor_id=project.owner_id,
        )
    else:
        operation = update_operation_type(
            session,
            operation_type=operation,
            project=project,
            display_name="Retrieve observed object",
            description=(
                "Retrieve the configured observed payload from its current frame and "
                "deliver it to the configured destination."
            ),
            adapter_config=config,
        )

    snapshot = capture_spatial_world_snapshot(
        session,
        model=model,
        captured_by=project.owner_id,
        label="Observed cup persisted inside refrigerator",
    )
    if not verify_spatial_world_snapshot(snapshot):
        raise RuntimeError("fridge acceptance snapshot failed integrity verification")
    cup_snapshot = next(row for row in snapshot.snapshot["entities"] if row["id"] == str(cup.id))
    if cup_snapshot["frame"]["parent_entity_id"] != str(fridge.id):
        raise RuntimeError("latest cup observation did not persist relative to the refrigerator")
    session.commit()
    return {
        "project_id": str(project.id),
        "site_model_id": str(model.id),
        "room_entity_id": str(room.id),
        "fridge_entity_id": str(fridge.id),
        "cup_entity_id": str(cup.id),
        "cup_entity_key": CUP_KEY,
        "robot_entity_id": str(robot.id),
        "destination_entity_id": str(destination.id),
        "operation_type_id": str(operation.id),
        "mapping_id": str(second_batch.mapping_id),
        "initial_observation_rematerialized": first_batch.rematerialized,
        "fridge_observation_rematerialized": second_batch.rematerialized,
        "identity_resolution": {
            "first": first_resolution.reason,
            "fridge": second_resolution.reason,
        },
        "world_snapshot_id": str(snapshot.id),
        "world_snapshot_hash": snapshot.content_hash,
        "cup_frame_path_entity_ids": cup_snapshot["frame"]["frame_path_entity_ids"],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-id", required=True)
    args = parser.parse_args()
    register_models()
    engine = create_ontology_cli_engine()
    with Session(engine) as session:
        project = session.get(Project, uuid.UUID(args.project_id))
        if project is None:
            raise SystemExit(f"project {args.project_id} not found")
        result = seed_fridge_world_acceptance(session, project)
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
