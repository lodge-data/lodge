from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.core.ontology.registry.core import create_entity
from backend.core.ontology.registry.relationships import create_relationship
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.site_models import SiteModelVersion
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.ontology.projection.contract import (
    ProjectionEnvelope,
    complete_projection_run,
    start_projection_run,
)
from backend.modules.ontology.spatial.placements import (
    SpatialObservation,
    place_entity,
    project_spatial_observations,
)
from backend.modules.ontology.spatial.snapshots import capture_spatial_world_snapshot
from backend.tests.integration.access.policy_enforcement_test_helpers import (
    add_project_member,
    client_for,
)
from backend.tests.integration.network.test_spatial_placements import _ready_room_model
from backend.tests.support.guest_access import define_dimension, restrict_record


def test_snapshot_audits_ontology_constraints_without_moving_the_observed_pose(
    db_session: Session,
    project: Project,
    admin_client: TestClient,
    normal_user: User,
) -> None:
    room, model = _ready_room_model(db_session, project)
    run, envelope = start_projection_run(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.ENTITY,
        source_asset_id=uuid.uuid4(),
        trigger_kind="test",
        projector_id="spatial_constraint_fixture",
        write_scope=f"test:spatial_constraint_fixture:{uuid.uuid4()}",
    )
    workpiece = _placed_box(
        db_session,
        project=project,
        model=model,
        name="Workpiece",
        position=(0.0, 0.0, 0.55),
        dimensions=(0.1, 0.1, 0.1),
        envelope=envelope,
    )
    platform = _placed_box(
        db_session,
        project=project,
        model=model,
        name="Platform",
        position=(0.0, 0.0, 0.25),
        dimensions=(1.0, 1.0, 0.5),
        envelope=envelope,
    )
    enclosure = _placed_box(
        db_session,
        project=project,
        model=model,
        name="Enclosure",
        position=(0.0, 0.0, 0.5),
        dimensions=(2.0, 2.0, 2.0),
        envelope=envelope,
    )
    obstacle = _placed_box(
        db_session,
        project=project,
        model=model,
        name="Obstacle",
        position=(0.05, 0.0, 0.55),
        dimensions=(0.1, 0.1, 0.1),
        envelope=envelope,
    )
    constraint_relationships = []
    for target, kind in (
        (platform, "support"),
        (enclosure, "containment"),
        (obstacle, "separation"),
    ):
        constraint_relationships.append(
            create_relationship(
                db_session,
                project.id,
                workpiece.id,
                target.id,
                f"fixture_{uuid.uuid4().hex[:8]}",
                {
                    "spatial_constraint": {
                        "schema": "lodge.spatial-constraint.v1",
                        "kind": kind,
                    }
                },
                projection_envelope=envelope,
            )
        )
    constraint_relationships.append(
        create_relationship(
            db_session,
            project.id,
            workpiece.id,
            platform.id,
            f"fixture_{uuid.uuid4().hex[:8]}",
            {
                "spatial_constraint": {
                    "schema": "lodge.spatial-constraint.v1",
                    "kind": "contact",
                    "subject_face": "z-",
                    "reference_face": "z+",
                    "minimum_overlap_m": 0.05,
                }
            },
            projection_envelope=envelope,
        )
    )
    complete_projection_run(db_session, run)

    before = capture_spatial_world_snapshot(db_session, model=model)
    before_constraints = _frame(before.snapshot, workpiece.id)["constraints"]
    assert {row["kind"]: row["status"] for row in before_constraints} == {
        "contact": "satisfied",
        "containment": "satisfied",
        "separation": "violated",
        "support": "satisfied",
    }

    observers = [
        create_entity(
            db_session, project.id, "camera", f"Camera {number}", projection_envelope=envelope
        )
        for number in (1, 2)
    ]
    observed_at = datetime.now(timezone.utc)
    project_spatial_observations(
        db_session,
        project_id=project.id,
        source_asset_id=uuid.uuid4(),
        source_asset_kind=AssetKind.ONTOLOGY_OPERATION,
        site_model_id=model.id,
        observations=[
            SpatialObservation(
                entity_id=workpiece.id,
                frame_entity_id=room.id,
                x_m=0.0,
                y_m=0.0,
                z_m=1.7,
                observed_at=observed_at,
                confidence=0.95,
                source_locator={"observer_entity_id": str(observers[0].id)},
            ),
            SpatialObservation(
                entity_id=workpiece.id,
                frame_entity_id=room.id,
                x_m=0.3,
                y_m=0.0,
                z_m=0.55,
                observed_at=observed_at,
                confidence=0.9,
                source_locator={"observer_entity_id": str(observers[1].id)},
            ),
        ],
    )
    after = capture_spatial_world_snapshot(db_session, model=model)
    frame = _frame(after.snapshot, workpiece.id)
    statuses = {row["kind"]: row["status"] for row in frame["constraints"]}

    assert after.schema_version == 9
    assert frame["position_m"] == [0.0, 0.0, 1.7]
    assert statuses == {
        "contact": "violated",
        "containment": "violated",
        "separation": "satisfied",
        "support": "violated",
    }
    candidate_statuses = {
        tuple(row["position_m"]): row["constraint_status"] for row in frame["belief"]["evidence"]
    }
    assert candidate_statuses == {
        (0.3, 0.0, 0.55): "satisfied",
        (0.0, 0.0, 1.7): "violated",
    }
    supported_candidate = next(
        row for row in frame["belief"]["evidence"] if row["position_m"] == [0.3, 0.0, 0.55]
    )
    supported_statuses = {row["kind"]: row["status"] for row in supported_candidate["constraints"]}
    assert supported_statuses == {
        "contact": "satisfied",
        "containment": "satisfied",
        "separation": "satisfied",
        "support": "satisfied",
    }
    assert _frame(before.snapshot, workpiece.id)["position_m"] == [0.0, 0.0, 0.55]
    assert all("spatial_constraint" in row["properties"] for row in after.snapshot["relationships"])

    response = admin_client.get(
        f"/api/network/site-models/{model.id}/entities/{workpiece.id}/spatial-belief",
        params={"as_of_epoch_seconds": observed_at.timestamp()},
    )
    assert response.status_code == 200, response.text
    detail = response.json()
    assert detail["entity_id"] == str(workpiece.id)
    assert detail["selected_transform_id"] == frame["belief"]["selected_transform_id"]
    assert detail["belief"]["evidence"] == frame["belief"]["evidence"]
    assert detail["selected_constraints"] == frame["constraints"]

    protected = constraint_relationships[0]
    protected_id = str(protected.id)
    defined = define_dimension(db_session, project, "clearance", ["constraints"])
    restrict_record(db_session, defined, "entity_relationships", protected.id, "constraints")
    db_session.flush()
    add_project_member(db_session, project, normal_user)
    viewer_client = client_for(admin_client, normal_user)
    visible = viewer_client.get(
        f"/api/network/site-models/{model.id}/entities/{workpiece.id}/spatial-belief",
        params={"as_of_epoch_seconds": observed_at.timestamp()},
    )
    # The database leaves the restricted relationship out of the viewer's read, so
    # the belief is audited against, and names, only the constraints they can see.
    assert visible.status_code == 200, visible.text
    assert protected_id not in visible.text
    assert [row["relationship_id"] for row in visible.json()["selected_constraints"]] == [
        row["relationship_id"]
        for row in detail["selected_constraints"]
        if row["relationship_id"] != protected_id
    ]


def test_snapshot_rejects_malformed_constraint_semantics(
    db_session: Session,
    project: Project,
) -> None:
    _room, model = _ready_room_model(db_session, project)
    run, envelope = start_projection_run(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.ENTITY,
        source_asset_id=uuid.uuid4(),
        trigger_kind="test",
        projector_id="spatial_constraint_fixture",
        write_scope=f"test:spatial_constraint_fixture:{uuid.uuid4()}",
    )
    left = _placed_box(
        db_session,
        project=project,
        model=model,
        name="Left",
        position=(0.0, 0.0, 0.5),
        dimensions=(0.1, 0.1, 0.1),
        envelope=envelope,
    )
    right = _placed_box(
        db_session,
        project=project,
        model=model,
        name="Right",
        position=(1.0, 0.0, 0.5),
        dimensions=(0.1, 0.1, 0.1),
        envelope=envelope,
    )
    create_relationship(
        db_session,
        project.id,
        left.id,
        right.id,
        "fixture_constraint",
        {
            "spatial_constraint": {
                "schema": "lodge.spatial-constraint.v1",
                "kind": "teleport_near",
            }
        },
        projection_envelope=envelope,
    )
    complete_projection_run(db_session, run)

    with pytest.raises(ValueError, match="kind is unsupported"):
        capture_spatial_world_snapshot(db_session, model=model)


def _placed_box(
    db_session: Session,
    *,
    project: Project,
    model: SiteModelVersion,
    name: str,
    position: tuple[float, float, float],
    dimensions: tuple[float, float, float],
    envelope: ProjectionEnvelope,
) -> Entity:
    entity = create_entity(
        db_session,
        project.id,
        "object",
        name,
        projection_envelope=envelope,
    )
    place_entity(
        db_session,
        model=model,
        entity=entity,
        x_m=position[0],
        y_m=position[1],
        z_m=position[2],
        observed_at=None,
        dimensions_m=dimensions,
        projection_envelope=envelope,
    )
    return entity


def _frame(snapshot: dict, entity_id: uuid.UUID) -> dict:
    return next(row for row in snapshot["entities"] if row["id"] == str(entity_id))["frame"]
