from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from sqlmodel import Session, col, select

from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.core.ontology.registry.core import create_entity
from backend.core.ontology.registry.relationships import create_relationship
from backend.models.knowledge.ontology_operations import OntologyOperationRun
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.knowledge.site_models import SpatialFrameTransform, SpatialWorldSnapshot
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.ontology.operations import (
    create_operation_run,
    create_operation_type,
    execute_operation_run,
)
from backend.modules.ontology.operations.errors import OperationValidationError
from backend.modules.ontology.operations.resource_task import execute_resource_task
from backend.modules.ontology.operations.resource_task_spatial_selection import (
    validate_spatial_candidate_selection_config,
)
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
from backend.tests.integration.network.test_spatial_placements import _ready_room_model
from backend.tests.support.alert_seed_helpers import operational_facility_type


def test_candidate_selection_operation_asserts_audited_pose_without_rewriting_evidence(
    db_session: Session,
    project: Project,
    admin_user,
    monkeypatch,
) -> None:
    room, model = _ready_room_model(db_session, project)
    # The second selection must still see the original evidence however slowly this runs.
    model.manifest = {
        **(model.manifest or {}),
        "spatial_belief_policy": {"fusion_window_ms": 10_000},
    }
    db_session.add(model)
    db_session.flush()
    workpiece_type = operational_facility_type(db_session, project, name="workpiece")
    fixture_run, envelope = start_projection_run(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind=AssetKind.ENTITY,
        source_asset_id=uuid.uuid4(),
        trigger_kind="test",
        projector_id="candidate_selection_fixture",
        write_scope=f"test:candidate_selection:{uuid.uuid4()}",
    )
    workpiece = create_entity(
        db_session,
        project.id,
        workpiece_type.name,
        "Audited workpiece",
        projection_envelope=envelope,
    )
    platform = create_entity(
        db_session,
        project.id,
        "object",
        "Support platform",
        projection_envelope=envelope,
    )
    obstacle = create_entity(
        db_session,
        project.id,
        "object",
        "Obstacle",
        projection_envelope=envelope,
    )
    for entity, position, dimensions in (
        (workpiece, (0.0, 0.0, 0.55), (0.1, 0.1, 0.1)),
        (platform, (0.0, 0.0, 0.25), (1.0, 1.0, 0.5)),
        (obstacle, (0.0, 0.0, 1.7), (0.1, 0.1, 0.1)),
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
            projection_envelope=envelope,
        )
    for target, kind in ((platform, "support"), (obstacle, "separation")):
        create_relationship(
            db_session,
            project.id,
            workpiece.id,
            target.id,
            f"fixture_{kind}",
            {
                "spatial_constraint": {
                    "schema": "lodge.spatial-constraint.v1",
                    "kind": kind,
                }
            },
            projection_envelope=envelope,
        )
    complete_projection_run(db_session, fixture_run)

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
                source_locator={"observer_entity_id": str(uuid.uuid4())},
            ),
            SpatialObservation(
                entity_id=workpiece.id,
                frame_entity_id=room.id,
                x_m=0.3,
                y_m=0.0,
                z_m=0.55,
                observed_at=observed_at,
                confidence=0.9,
                source_locator={"observer_entity_id": str(uuid.uuid4())},
            ),
        ],
    )
    discovery = capture_spatial_world_snapshot(db_session, model=model)
    discovery_frame = _frame(discovery, workpiece.id)
    assert discovery_frame["position_m"] == [0.0, 0.0, 1.7]
    candidate = next(
        row
        for row in discovery_frame["belief"]["evidence"]
        if row["constraint_status"] == "satisfied"
    )
    rejected_candidate = next(
        row
        for row in discovery_frame["belief"]["evidence"]
        if row["constraint_status"] == "violated"
    )
    original_claims = list(
        db_session.exec(
            select(SpatialFrameTransform).where(
                SpatialFrameTransform.site_model_id == model.id,
                SpatialFrameTransform.child_entity_id == workpiece.id,
                col(SpatialFrameTransform.observed_at).is_not(None),
            )
        ).all()
    )
    original_claims_by_id = {row.id: row.model_dump() for row in original_claims}

    operation = create_operation_type(
        db_session,
        project=project,
        name="select_spatial_candidate",
        display_name="Select spatial candidate",
        target_entity_type=workpiece_type.name,
        parameter_schema={
            "type": "object",
            "properties": {"candidate_transform_id": {"type": "string", "format": "uuid"}},
            "required": ["candidate_transform_id"],
            "additionalProperties": False,
        },
        approval_policy={"requires_approval": False, "allow_auto_execute": True},
        execution_adapter="resource_task",
        adapter_config={
            "roles": [{"name": "subject", "entity_refs": ["target"]}],
            "driver": "spatial_candidate_selection",
            "site_model_id": str(model.id),
            "subject_role": "subject",
        },
        actor_id=admin_user.id,
    )
    run = create_operation_run(
        db_session,
        operation_type=operation,
        target_entity=workpiece,
        parameters={"candidate_transform_id": candidate["transform_id"]},
        rationale="Select the physically valid candidate from preserved sensor evidence",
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
    db_session.commit()
    execute_resource_task(db_session, run_id=run.id)

    completed = db_session.get(OntologyOperationRun, run.id)
    assert completed is not None
    assert completed.status == "succeeded", completed.error
    result = completed.result["resource_task"]["spatial_candidate_selection"]
    input_snapshot = db_session.get(SpatialWorldSnapshot, uuid.UUID(result["input_snapshot_id"]))
    output_snapshot = db_session.get(SpatialWorldSnapshot, uuid.UUID(result["output_snapshot_id"]))
    projection = db_session.get(OntologyProjectionRun, uuid.UUID(result["projection_run_id"]))
    asserted = db_session.get(SpatialFrameTransform, uuid.UUID(result["asserted_transform_id"]))

    assert input_snapshot is not None and verify_spatial_world_snapshot(input_snapshot)
    assert output_snapshot is not None and verify_spatial_world_snapshot(output_snapshot)
    assert projection is not None and asserted is not None
    assert input_snapshot.source_operation_run_id == completed.id
    assert output_snapshot.source_operation_run_id == completed.id
    assert input_snapshot.content_hash == result["input_snapshot_hash"]
    assert output_snapshot.content_hash == result["output_snapshot_hash"]
    assert _frame(input_snapshot, workpiece.id)["position_m"] == [0.0, 0.0, 1.7]
    output_frame = _frame(output_snapshot, workpiece.id)
    assert output_frame["position_m"] == [0.3, 0.0, 0.55]
    assert output_frame["transform_id"] == str(asserted.id)
    assert output_frame["review_status"] == "manual_asserted"
    assert asserted.projector_id == "resource_task:spatial_candidate_selection"
    assert asserted.review_status == "manual_asserted"
    assert result["candidate_constraint_status"] == "satisfied"
    assert {row["transform_id"] for row in result["alternatives"]} == {
        str(row.id) for row in original_claims
    }
    assert projection.source_locator == {
        "kind": "spatial_candidate_selection",
        "operation_run_id": str(completed.id),
    }
    assert projection.metadata_json["candidate_claim_fingerprint"] == candidate["claim_fingerprint"]
    assert projection.metadata_json["input_snapshot_hash"] == input_snapshot.content_hash

    preserved_claims = list(
        db_session.exec(
            select(SpatialFrameTransform).where(
                SpatialFrameTransform.id.in_(list(original_claims_by_id))
            )
        ).all()
    )
    assert {row.id: row.model_dump() for row in preserved_claims} == original_claims_by_id
    all_observed_claims = list(
        db_session.exec(
            select(SpatialFrameTransform).where(
                SpatialFrameTransform.site_model_id == model.id,
                SpatialFrameTransform.child_entity_id == workpiece.id,
                col(SpatialFrameTransform.observed_at).is_not(None),
            )
        ).all()
    )
    assert len(all_observed_claims) == len(original_claims) + 1

    db_session.commit()
    rejected_run = create_operation_run(
        db_session,
        operation_type=operation,
        target_entity=workpiece,
        parameters={"candidate_transform_id": rejected_candidate["transform_id"]},
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    execute_operation_run(
        db_session,
        run=rejected_run,
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    db_session.commit()
    snapshot_count = len(
        list(
            db_session.exec(
                select(SpatialWorldSnapshot).where(SpatialWorldSnapshot.site_model_id == model.id)
            ).all()
        )
    )
    assertion_count = len(
        list(
            db_session.exec(
                select(SpatialFrameTransform).where(
                    SpatialFrameTransform.site_model_id == model.id,
                    SpatialFrameTransform.child_entity_id == workpiece.id,
                    SpatialFrameTransform.review_status == "manual_asserted",
                )
            ).all()
        )
    )

    execute_resource_task(db_session, run_id=rejected_run.id)

    db_session.refresh(rejected_run)
    assert rejected_run.status == "failed"
    assert rejected_run.error == "candidate constraint status is not allowed by operation policy"
    assert (
        len(
            list(
                db_session.exec(
                    select(SpatialWorldSnapshot).where(
                        SpatialWorldSnapshot.site_model_id == model.id
                    )
                ).all()
            )
        )
        == snapshot_count
    )
    assert (
        len(
            list(
                db_session.exec(
                    select(SpatialFrameTransform).where(
                        SpatialFrameTransform.site_model_id == model.id,
                        SpatialFrameTransform.child_entity_id == workpiece.id,
                        SpatialFrameTransform.review_status == "manual_asserted",
                    )
                ).all()
            )
        )
        == assertion_count
    )


def test_candidate_selection_config_rejects_ambiguous_policy() -> None:
    with pytest.raises(OperationValidationError, match="must not contain duplicates"):
        validate_spatial_candidate_selection_config(
            {
                "roles": [{"name": "subject", "entity_refs": ["target"]}],
                "driver": "spatial_candidate_selection",
                "site_model_id": str(uuid.uuid4()),
                "subject_role": "subject",
                "allowed_constraint_statuses": ["satisfied", "satisfied"],
            }
        )


def _frame(snapshot: SpatialWorldSnapshot, entity_id: uuid.UUID) -> dict:
    return next(row for row in snapshot.snapshot["entities"] if row["id"] == str(entity_id))[
        "frame"
    ]
