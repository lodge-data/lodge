from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.api.ontology import operation_detail_reads
from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import (
    STRATUM_OPERATIONAL,
    EntityTypeDefinition,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.operations import create_operation_run, create_operation_type
from backend.modules.ontology.operations.external_task_comparison import (
    COMPARISON_CONTROL_HASH_FIELDS,
    COMPARISON_CONTROL_SCHEMA,
)

pytestmark = pytest.mark.integration


def _external_result(snapshot_id: uuid.UUID, snapshot_hash: str, value: float) -> dict:
    frame_id = uuid.UUID("50000000-0000-4000-8000-000000000003")
    return {
        "execution_kind": "external_spatial_task",
        "protocol_version": "lodge.external-task.v1",
        "endpoint_id": "test-isaac",
        "task_type": "test.motion.v1",
        "task_id": str(uuid.uuid4()),
        "world_snapshot_id": str(snapshot_id),
        "world_snapshot_hash": snapshot_hash,
        "site_model_id": str(uuid.UUID("50000000-0000-4000-8000-000000000001")),
        "observation_count": 0,
        "input_artifacts": [],
        "output_artifacts": [],
        "result": {
            "comparison_control": {
                "schema": COMPARISON_CONTROL_SCHEMA,
                **{field: "b" * 64 for field in COMPARISON_CONTROL_HASH_FIELDS},
            },
            "controller": f"controller-{value}",
            "controller_version": "1",
        },
        "spatial_outcome": {
            "schema": "lodge.spatial-outcome.v1",
            "frame_entity_id": str(frame_id),
            "duration_seconds": value,
            "trajectories": [
                {
                    "entity_id": str(uuid.UUID("50000000-0000-4000-8000-000000000004")),
                    "samples": [
                        {"offset_seconds": 0.0, "position_m": [0.0, 0.0, 0.0]},
                        {"offset_seconds": value, "position_m": [value, 0.0, 0.0]},
                    ],
                }
            ],
        },
        "result_metric_evaluation": {
            "schema": "lodge.external-task-metric-evaluation.v1",
            "status": "passed",
            "metrics": [
                {
                    "name": "duration_seconds",
                    "display_name": "Duration",
                    "unit": "s",
                    "maximum": 10.0,
                    "value": value,
                    "passed": True,
                }
            ],
        },
    }


def _comparison_runs(session: Session, project: Project, admin_user) -> tuple:
    session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="comparison_robot",
            display_name="Comparison robot",
            stratum=STRATUM_OPERATIONAL,
            operational_config={
                "enabled": True,
                "initial_state": "ready",
                "states": [{"name": "ready", "display_name": "Ready"}],
            },
        )
    )
    target = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="comparison_robot",
        canonical_name="Comparison robot",
        properties={},
    )
    session.add(target)
    session.commit()
    session.refresh(target)
    operation_type = create_operation_type(
        session,
        project=project,
        name="compare_motion",
        display_name="Compare motion",
        target_entity_type=target.entity_type,
        approval_policy={"requires_approval": False, "allow_auto_execute": True},
        execution_adapter="noop",
        actor_id=admin_user.id,
    )
    snapshot_id = uuid.UUID("50000000-0000-4000-8000-000000000002")
    runs = []
    for index, duration in enumerate((2.0, 3.0), start=1):
        run = create_operation_run(
            session,
            operation_type=operation_type,
            target_entity=target,
            actor_id=admin_user.id,
            caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
        )
        run.status = "succeeded"
        run.result = {
            "resource_task": {"external_task": _external_result(snapshot_id, "a" * 64, duration)}
        }
        runs.append(run)
        session.add(run)
    session.commit()
    return tuple(runs)


def test_operation_comparison_route_returns_selected_same_snapshot_futures(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user,
) -> None:
    runs = _comparison_runs(db_session, project, admin_user)

    response = admin_client.get(
        "/api/ontology/operation-runs/comparison",
        params=[("run_id", str(run.id)) for run in runs],
    )

    assert response.status_code == 200, response.text
    comparison = response.json()
    assert comparison["schema"] == "lodge.external-task-outcome-comparison.v1"
    assert comparison["same_task_type"] is True
    assert comparison["control_audit"]["status"] == "identical"
    assert comparison["control_audit"]["controlled"] is True
    assert [row["metrics"][0]["value"] for row in comparison["alternatives"]] == [2.0, 3.0]
    assert [row["controller"] for row in comparison["alternatives"]] == [
        {"name": "controller-2.0", "version": "1"},
        {"name": "controller-3.0", "version": "1"},
    ]
    assert [row["operation_run_id"] for row in comparison["alternatives"]] == [
        str(run.id) for run in runs
    ]


def test_operation_comparison_route_rejects_duplicate_or_missing_runs(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user,
) -> None:
    runs = _comparison_runs(db_session, project, admin_user)
    duplicate = admin_client.get(
        "/api/ontology/operation-runs/comparison",
        params=[("run_id", str(runs[0].id)), ("run_id", str(runs[0].id))],
    )
    missing = admin_client.get(
        "/api/ontology/operation-runs/comparison",
        params=[("run_id", str(runs[0].id)), ("run_id", str(uuid.uuid4()))],
    )

    assert duplicate.status_code == 422
    assert missing.status_code == 404


def test_operation_comparison_checks_canonical_access_for_every_run(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runs = _comparison_runs(db_session, project, admin_user)
    checked: list[uuid.UUID] = []

    def record_subject_check(session, *, run, operation) -> None:
        assert session is not None
        assert operation == "read"
        checked.append(run.id)

    monkeypatch.setattr(
        operation_detail_reads,
        "enforce_operation_run_subject",
        record_subject_check,
    )

    response = admin_client.get(
        "/api/ontology/operation-runs/comparison",
        params=[("run_id", str(run.id)) for run in runs],
    )

    assert response.status_code == 200, response.text
    assert checked == [run.id for run in runs]
