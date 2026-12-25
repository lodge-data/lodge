from __future__ import annotations

import uuid
from typing import Any

from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.models.events.domain_events import DomainEvent
from backend.models.knowledge.engineering_verification_dispositions import (
    EngineeringVerificationDisposition,
)
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operations import (
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)
from backend.models.projects.projects import Project


def _verification_run(
    session: Session,
    project: Project,
) -> tuple[OntologyOperationRun, Entity, Entity]:
    target = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="vehicle_configuration",
        canonical_name="Husky A300 15 degree configuration",
        properties={},
    )
    requirement = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="requirement",
        canonical_name="Operate on a 15 degree grade",
        properties={"maximum_grade_deg": 15},
    )
    hazard = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="hazard",
        canonical_name="Vehicle rollover",
        properties={"severity": "critical"},
    )
    operation_type = OntologyOperationTypeDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        key="verify_grade_envelope",
        name="verify_grade_envelope",
        display_name="Verify grade envelope",
        target_entity_type="vehicle_configuration",
        execution_adapter="resource_task",
    )
    session.add_all([target, requirement, hazard, operation_type])
    session.commit()
    for row in (target, requirement, hazard, operation_type):
        session.refresh(row)
    assessment = {
        "schema": "lodge.engineering-verification-assessment.v1",
        "status": "passed",
        "basis": {
            "site_model_id": str(uuid.uuid4()),
            "world_snapshot_id": str(uuid.uuid4()),
            "world_snapshot_sha256": "d" * 64,
            "world_snapshot_captured_at": "2026-09-20T04:00:00+00:00",
        },
        "criteria": [
            {
                "criterion_id": "REQ-GRADE-001.roll-envelope",
                "status": "passed",
                "requirement": {
                    "entity_id": str(requirement.id),
                    "name": requirement.canonical_name,
                    "revision_sha256": "a" * 64,
                },
                "hazards": [
                    {
                        "entity_id": str(hazard.id),
                        "name": hazard.canonical_name,
                        "revision_sha256": "b" * 64,
                    }
                ],
                "method": "test",
                "metric": {
                    "name": "maximum_roll_deg",
                    "maximum": 15.0,
                    "value": 14.5,
                    "passed": True,
                },
                "evidence": {
                    "file_id": str(uuid.uuid4()),
                    "sha256": "c" * 64,
                },
            }
        ],
        "decision_effect": "evidence_only",
        "closure": {"status": "requires_human_disposition", "automatic": False},
    }
    run = OntologyOperationRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        operation_type_id=operation_type.id,
        target_entity_id=target.id,
        status="succeeded",
        result={
            "resource_task": {
                "external_task": {"verification_assessment": assessment}
            }
        },
    )
    session.add(run)
    session.commit()
    session.refresh(run)
    return run, requirement, hazard


def _current_refresh(_session, *, run):
    return {
        "schema": "lodge.engineering-verification-refresh.v1",
        "status": "current",
        "checked_at": "2026-09-20T04:01:00+00:00",
        "reasons": [],
    }


def test_human_disposition_is_idempotent_and_exposes_traceability(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch,
) -> None:
    run, requirement, hazard = _verification_run(db_session, project)
    monkeypatch.setattr(
        "backend.modules.ontology.operations.external_task_verification_dispositions."
        "current_verification_refresh",
        _current_refresh,
    )
    monkeypatch.setattr(
        "backend.api.ontology.operation_verification.current_verification_refresh",
        _current_refresh,
    )
    request_id = uuid.uuid4()
    body = {
        "request_id": str(request_id),
        "criterion_id": "REQ-GRADE-001.roll-envelope",
        "decision": "accept",
        "rationale": "The measured result is inside the documented 15 degree envelope.",
        "close_requirement": True,
        "close_hazard_ids": [str(hazard.id)],
    }

    created = admin_client.post(
        f"/api/ontology/operation-runs/{run.id}/verification-dispositions",
        json=body,
    )
    retry = admin_client.post(
        f"/api/ontology/operation-runs/{run.id}/verification-dispositions",
        json=body,
    )
    history = admin_client.get(
        f"/api/ontology/operation-runs/{run.id}/verification-dispositions"
    )

    assert created.status_code == 200, created.text
    assert retry.status_code == 200, retry.text
    assert created.json()["created"] is True
    assert retry.json()["created"] is False
    assert created.json()["disposition"]["id"] == retry.json()["disposition"]["id"]
    assert created.json()["traceability"]["status"] == "verified"
    closures = created.json()["disposition"]["closures"]
    assert {(row["subject_kind"], row["entity_id"]) for row in closures} == {
        ("requirement", str(requirement.id)),
        ("hazard", str(hazard.id)),
    }
    assert history.status_code == 200, history.text
    assert history.json()["traceability"]["status"] == "verified"
    assert len(history.json()["dispositions"]) == 1
    assert len(db_session.exec(select(EngineeringVerificationDisposition)).all()) == 1
    events = db_session.exec(
        select(DomainEvent).where(DomainEvent.verb == "ontology.verification.dispositioned")
    ).all()
    assert len(events) == 1


def test_unbound_hazard_closure_fails_closed(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch,
) -> None:
    run, _requirement, _hazard = _verification_run(db_session, project)
    monkeypatch.setattr(
        "backend.modules.ontology.operations.external_task_verification_dispositions."
        "current_verification_refresh",
        _current_refresh,
    )

    response = admin_client.post(
        f"/api/ontology/operation-runs/{run.id}/verification-dispositions",
        json={
            "request_id": str(uuid.uuid4()),
            "criterion_id": "REQ-GRADE-001.roll-envelope",
            "decision": "accept",
            "rationale": "Attempt to close an unrelated hazard.",
            "close_hazard_ids": [str(uuid.uuid4())],
        },
    )

    assert response.status_code == 409
    assert "only hazards bound" in response.json()["detail"]
    assert db_session.exec(select(EngineeringVerificationDisposition)).all() == []


def test_nonacceptance_cannot_close_any_subject(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    run, _requirement, _hazard = _verification_run(db_session, project)

    response = admin_client.post(
        f"/api/ontology/operation-runs/{run.id}/verification-dispositions",
        json={
            "request_id": str(uuid.uuid4()),
            "criterion_id": "REQ-GRADE-001.roll-envelope",
            "decision": "request_revision",
            "rationale": "The evidence needs revision.",
            "close_requirement": True,
        },
    )

    assert response.status_code == 422
    assert db_session.exec(select(EngineeringVerificationDisposition)).all() == []


def test_unmanaged_supporting_evidence_is_not_accepted(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    run, _requirement, _hazard = _verification_run(db_session, project)

    response = admin_client.post(
        f"/api/ontology/operation-runs/{run.id}/verification-dispositions",
        json={
            "request_id": str(uuid.uuid4()),
            "criterion_id": "REQ-GRADE-001.roll-envelope",
            "decision": "reject",
            "rationale": "Only governed assessment evidence may support this review.",
            "supporting_evidence": [
                {"kind": "external_reference", "source_uri": "https://invalid.example"}
            ],
        },
    )

    assert response.status_code == 422
    assert db_session.exec(select(EngineeringVerificationDisposition)).all() == []


def test_duplicate_hazard_closures_are_rejected_at_the_request_boundary(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    run, _requirement, hazard = _verification_run(db_session, project)

    response = admin_client.post(
        f"/api/ontology/operation-runs/{run.id}/verification-dispositions",
        json={
            "request_id": str(uuid.uuid4()),
            "criterion_id": "REQ-GRADE-001.roll-envelope",
            "decision": "accept",
            "rationale": "Each closure subject must occur exactly once.",
            "close_hazard_ids": [str(hazard.id), str(hazard.id)],
        },
    )

    assert response.status_code == 422
    assert db_session.exec(select(EngineeringVerificationDisposition)).all() == []


def test_service_account_cannot_disposition_engineering_evidence(
    app: Any,
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    run, _requirement, _hazard = _verification_run(db_session, project)
    from backend.api.auth.dependencies import get_current_user
    from backend.core.auth.base import AuthUser

    def _as_service_account() -> AuthUser:
        return AuthUser(
            user_id=str(uuid.uuid4()),
            email="verification-agent@example.invalid",
            display_name="Verification agent",
            principal_kind="service_account",
        )

    app.dependency_overrides[get_current_user] = _as_service_account
    try:
        response = admin_client.post(
            f"/api/ontology/operation-runs/{run.id}/verification-dispositions",
            json={
                "request_id": str(uuid.uuid4()),
                "criterion_id": "REQ-GRADE-001.roll-envelope",
                "decision": "accept",
                "rationale": "Automated closure must be rejected.",
            },
        )
    finally:
        app.dependency_overrides.pop(get_current_user, None)

    assert response.status_code == 403
    assert response.json()["detail"] == "an interactive human reviewer session is required"
    assert db_session.exec(select(EngineeringVerificationDisposition)).all() == []


def test_human_owned_api_key_cannot_disposition_engineering_evidence(
    app: Any,
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    run, _requirement, _hazard = _verification_run(db_session, project)
    from backend.api.auth.dependencies import get_current_user
    from backend.core.auth.base import AuthUser

    def _as_human_api_key() -> AuthUser:
        return AuthUser(
            user_id=str(uuid.uuid4()),
            email="engineer@example.invalid",
            display_name="Responsible engineer",
            principal_kind="user",
            granted_scopes=["write:ontology"],
        )

    app.dependency_overrides[get_current_user] = _as_human_api_key
    try:
        response = admin_client.post(
            f"/api/ontology/operation-runs/{run.id}/verification-dispositions",
            json={
                "request_id": str(uuid.uuid4()),
                "criterion_id": "REQ-GRADE-001.roll-envelope",
                "decision": "accept",
                "rationale": "API keys must not stand in for an interactive review.",
            },
        )
    finally:
        app.dependency_overrides.pop(get_current_user, None)

    assert response.status_code == 403
    assert response.json()["detail"] == "an interactive human reviewer session is required"
    assert db_session.exec(select(EngineeringVerificationDisposition)).all() == []
