from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, col, select

from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operations import (
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)
from backend.models.knowledge.site_models import (
    SiteModelEntityGeometry,
    SpatialFrameTransform,
    SpatialWorldSnapshot,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.operations import create_operation_run, execute_operation_run
from backend.modules.ontology.operations.resource_task import execute_resource_task
from backend.modules.ontology.spatial.snapshot_integrity import verify_spatial_world_snapshot
from backend.scripts.seeds.seed_fridge_world_acceptance import (
    CUP_KEY,
    seed_fridge_world_acceptance,
)
from backend.tests.integration.network.test_spatial_placements import _ready_room_model

pytestmark = pytest.mark.usefixtures("native_scratch_for_small_tests")


def test_observed_cup_persists_in_fridge_and_drives_virtual_retrieval(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user,
    monkeypatch,
) -> None:
    room, model = _ready_room_model(db_session, project)

    seeded = seed_fridge_world_acceptance(
        db_session,
        project,
        room=room,
        model=model,
    )
    cup_id = uuid.UUID(str(seeded["cup_entity_id"]))
    fridge_id = uuid.UUID(str(seeded["fridge_entity_id"]))
    robot_id = uuid.UUID(str(seeded["robot_entity_id"]))
    snapshot = db_session.get(
        SpatialWorldSnapshot,
        uuid.UUID(str(seeded["world_snapshot_id"])),
    )
    cup = db_session.get(Entity, cup_id)
    assert cup is not None
    assert snapshot is not None
    assert verify_spatial_world_snapshot(snapshot)
    assert seeded["cup_entity_key"] == CUP_KEY
    assert seeded["initial_observation_rematerialized"] is True
    assert seeded["fridge_observation_rematerialized"] is False
    assert seeded["cup_frame_path_entity_ids"] == [
        str(cup_id),
        str(fridge_id),
        str(room.id),
    ]

    observed_transforms = list(
        db_session.exec(
            select(SpatialFrameTransform)
            .where(SpatialFrameTransform.child_entity_id == cup_id)
            .order_by(col(SpatialFrameTransform.observed_at))
        ).all()
    )
    assert [row.parent_entity_id for row in observed_transforms] == [room.id, fridge_id]
    assert all(row.projector_id.startswith("observation_mapping:") for row in observed_transforms)
    geometry = db_session.exec(
        select(SiteModelEntityGeometry).where(
            SiteModelEntityGeometry.site_model_id == model.id,
            SiteModelEntityGeometry.entity_id == cup_id,
        )
    ).one()
    assert (geometry.width_m, geometry.depth_m, geometry.height_m) == (0.09, 0.09, 0.12)
    for forbidden in (
        "spatial_frame_entity_id",
        "local_x_m",
        "local_y_m",
        "local_z_m",
        "width_m",
        "depth_m",
        "height_m",
    ):
        assert forbidden not in cup.properties

    operation = db_session.get(
        OntologyOperationTypeDefinition,
        uuid.UUID(str(seeded["operation_type_id"])),
    )
    robot = db_session.get(Entity, robot_id)
    assert operation is not None and robot is not None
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

    completed = db_session.get(OntologyOperationRun, run.id)
    assert completed is not None
    assert completed.status == "succeeded", completed.error
    simulation = completed.result["resource_task"]["spatial_simulation"]
    assert simulation["item_entity_id"] == str(cup_id)
    assert simulation["resource_entity_id"] == str(robot_id)
    assert simulation["world_snapshot_hash"]
    operation_snapshot = db_session.get(
        SpatialWorldSnapshot,
        uuid.UUID(simulation["world_snapshot_id"]),
    )
    assert operation_snapshot is not None
    assert operation_snapshot.source_operation_run_id == completed.id
    assert verify_spatial_world_snapshot(operation_snapshot)
    input_cup = next(
        row for row in operation_snapshot.snapshot["entities"] if row["id"] == str(cup_id)
    )
    assert input_cup["frame"]["parent_entity_id"] == str(fridge_id)
    assert input_cup["frame"]["frame_path_entity_ids"] == [
        str(cup_id),
        str(fridge_id),
        str(room.id),
    ]

    comparison_response = admin_client.get(
        f"/api/network/spatial-world-snapshots/{operation_snapshot.id}/placements"
    )
    assert comparison_response.status_code == 200, comparison_response.text
    comparison = comparison_response.json()
    assert comparison["snapshot"]["source_operation_run_id"] == str(completed.id)
    assert comparison["snapshot"]["content_hash"] == simulation["world_snapshot_hash"]
    frozen_cup = next(row for row in comparison["placements"] if row["entity_id"] == str(cup_id))
    assert frozen_cup["position"] == input_cup["frame"]["position_m"]
    assert frozen_cup["frame_path_entity_ids"] == [
        str(cup_id),
        str(fridge_id),
        str(room.id),
    ]

    simulated = list(
        db_session.exec(
            select(SpatialFrameTransform).where(
                SpatialFrameTransform.projection_run_id
                == uuid.UUID(simulation["projection_run_id"])
            )
        ).all()
    )
    delivered = max(
        (row for row in simulated if row.child_entity_id == cup_id),
        key=lambda row: row.observed_at,
    )
    assert delivered.parent_entity_id == room.id
    assert len(simulated) == 25
