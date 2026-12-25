from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock

from backend.modules.ontology.operations.external_task_verification_refresh import (
    _refresh_status,
    verification_refresh_fingerprint,
    verification_subject_entity_ids,
)


def _assessment(requirement_id: uuid.UUID, file_id: uuid.UUID, captured_at: datetime) -> dict:
    return {
        "basis": {
            "site_model_id": str(uuid.uuid4()),
            "world_snapshot_captured_at": captured_at.isoformat(),
        },
        "criteria": [
            {
                "criterion_id": "REQ-GRADE-001.roll-envelope",
                "requirement": {
                    "entity_id": str(requirement_id),
                    "revision_sha256": "expected",
                },
                "evidence": {"file_id": str(file_id), "sha256": "c" * 64},
                "maximum_snapshot_age_seconds": 3600,
            }
        ],
    }


def test_refresh_status_detects_requirement_evidence_model_and_time_changes(monkeypatch) -> None:
    now = datetime(2026, 9, 19, 13, tzinfo=timezone.utc)
    requirement_id = uuid.uuid4()
    file_id = uuid.uuid4()
    model_id = uuid.uuid4()
    current_model_id = uuid.uuid4()
    facility_id = uuid.uuid4()
    tenant_id = uuid.uuid4()
    project_id = uuid.uuid4()
    model = SimpleNamespace(
        id=model_id,
        tenant_id=tenant_id,
        project_id=project_id,
        project_branch_id=None,
        facility_entity_id=facility_id,
    )
    current_model = SimpleNamespace(id=current_model_id)
    entity = SimpleNamespace(archived_at=None)
    file = SimpleNamespace(
        tenant_id=tenant_id,
        project_id=project_id,
        project_branch_id=None,
        archived_at=None,
        deleted_at=None,
        content_hash="d" * 64,
    )
    assessment = _assessment(requirement_id, file_id, now - timedelta(hours=2))
    assessment["basis"]["site_model_id"] = str(model_id)
    monkeypatch.setattr(
        "backend.modules.ontology.operations.external_task_verification_refresh."
        "requirement_revision_sha256",
        lambda _session, _entity: "revised",
    )

    status = _refresh_status(
        session=Mock(),
        assessment=assessment,
        run=SimpleNamespace(
            tenant_id=tenant_id,
            project_id=project_id,
            project_branch_id=None,
        ),
        entities_by_id={requirement_id: entity},
        models={model_id: model},
        files={file_id: file},
        latest_by_scope={
            (tenant_id, project_id, None, facility_id): current_model,
        },
        now=now,
    )

    assert status["status"] == "refresh_required"
    assert {reason["reason"] for reason in status["reasons"]} == {
        "site_model_superseded",
        "requirement_revised",
        "evidence_changed",
        "world_snapshot_expired",
    }


def test_refresh_status_remains_current_when_every_basis_is_unchanged(monkeypatch) -> None:
    now = datetime(2026, 9, 19, 13, tzinfo=timezone.utc)
    requirement_id = uuid.uuid4()
    file_id = uuid.uuid4()
    model_id = uuid.uuid4()
    facility_id = uuid.uuid4()
    model = SimpleNamespace(
        id=model_id,
        tenant_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        project_branch_id=None,
        facility_entity_id=facility_id,
    )
    entity = SimpleNamespace(archived_at=None)
    file = SimpleNamespace(
        tenant_id=model.tenant_id,
        project_id=model.project_id,
        project_branch_id=None,
        archived_at=None,
        deleted_at=None,
        content_hash="c" * 64,
    )
    assessment = _assessment(requirement_id, file_id, now - timedelta(minutes=5))
    assessment["basis"]["site_model_id"] = str(model_id)
    monkeypatch.setattr(
        "backend.modules.ontology.operations.external_task_verification_refresh."
        "requirement_revision_sha256",
        lambda _session, _entity: "expected",
    )

    status = _refresh_status(
        session=Mock(),
        assessment=assessment,
        run=SimpleNamespace(
            tenant_id=model.tenant_id,
            project_id=model.project_id,
            project_branch_id=None,
        ),
        entities_by_id={requirement_id: entity},
        models={model_id: model},
        files={file_id: file},
        latest_by_scope={
            (
                model.tenant_id,
                model.project_id,
                model.project_branch_id,
                facility_id,
            ): model,
        },
        now=now,
    )

    assert status["status"] == "current"
    assert status["reasons"] == []


def test_malformed_persisted_assessment_fails_scope_validation() -> None:
    run = SimpleNamespace(
        result={
            "resource_task": {
                "external_task": {
                    "verification_assessment": {
                        "schema": "lodge.engineering-verification-assessment.v1",
                        "criteria": [{"requirement": {"entity_id": "not-a-uuid"}}],
                    }
                }
            }
        }
    )

    assert verification_subject_entity_ids(run) == (set(), False)


def test_refresh_status_detects_revised_bound_hazard(monkeypatch) -> None:
    now = datetime(2026, 9, 20, 4, tzinfo=timezone.utc)
    requirement_id = uuid.uuid4()
    hazard_id = uuid.uuid4()
    file_id = uuid.uuid4()
    assessment = _assessment(requirement_id, file_id, now)
    assessment["criteria"][0]["hazards"] = [
        {"entity_id": str(hazard_id), "revision_sha256": "old-hazard"}
    ]
    model_id = uuid.UUID(assessment["basis"]["site_model_id"])
    model = SimpleNamespace(
        id=model_id,
        tenant_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        project_branch_id=None,
        facility_entity_id=uuid.uuid4(),
    )
    entity = SimpleNamespace(archived_at=None)
    evidence = SimpleNamespace(
        tenant_id=model.tenant_id,
        project_id=model.project_id,
        project_branch_id=None,
        archived_at=None,
        deleted_at=None,
        content_hash="c" * 64,
    )
    monkeypatch.setattr(
        "backend.modules.ontology.operations.external_task_verification_refresh."
        "requirement_revision_sha256",
        lambda _session, value: "expected" if value is entity else "new-hazard",
    )

    status = _refresh_status(
        session=Mock(),
        assessment=assessment,
        run=SimpleNamespace(
            tenant_id=model.tenant_id,
            project_id=model.project_id,
            project_branch_id=None,
        ),
        entities_by_id={requirement_id: entity, hazard_id: SimpleNamespace(archived_at=None)},
        models={model_id: model},
        files={file_id: evidence},
        latest_by_scope={
            (model.tenant_id, model.project_id, None, model.facility_entity_id): model
        },
        now=now,
    )

    assert status["status"] == "refresh_required"
    assert {reason["reason"] for reason in status["reasons"]} == {"hazard_revised"}


def test_refresh_fingerprint_changes_with_exact_revision_not_check_time() -> None:
    assessment = {"schema": "lodge.engineering-verification-assessment.v1"}
    first_reasons = [
        {
            "criterion_id": "grade-envelope",
            "reason": "requirement_revised",
            "entity_id": str(uuid.uuid4()),
            "current_revision_sha256": "a" * 64,
        }
    ]
    first = verification_refresh_fingerprint(
        assessment=assessment,
        status="refresh_required",
        reasons=first_reasons,
    )
    reordered = verification_refresh_fingerprint(
        assessment=assessment,
        status="refresh_required",
        reasons=list(reversed(first_reasons)),
    )
    second = verification_refresh_fingerprint(
        assessment=assessment,
        status="refresh_required",
        reasons=[{**first_reasons[0], "current_revision_sha256": "b" * 64}],
    )

    assert first == reordered
    assert first != second
