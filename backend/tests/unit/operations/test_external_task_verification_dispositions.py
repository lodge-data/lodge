from __future__ import annotations

import uuid
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from backend.models.knowledge.engineering_verification_dispositions import (
    EngineeringVerificationDisposition,
)
from backend.modules.ontology.operations.errors import OperationValidationError
from backend.modules.ontology.operations.external_task_verification_dispositions import (
    append_verification_disposition,
    assessment_sha256,
    build_verification_traceability,
)


def _assessment(*, status: str = "passed") -> tuple[dict, uuid.UUID, uuid.UUID]:
    requirement_id = uuid.uuid4()
    hazard_id = uuid.uuid4()
    assessment = {
        "schema": "lodge.engineering-verification-assessment.v1",
        "status": status,
        "evaluated_at": "2026-09-20T04:00:00+00:00",
        "basis": {
            "site_model_id": str(uuid.uuid4()),
            "world_snapshot_id": str(uuid.uuid4()),
        },
        "criteria": [
            {
                "criterion_id": "REQ-GRADE-001.roll-envelope",
                "status": status,
                "requirement": {
                    "entity_id": str(requirement_id),
                    "name": "Operate on a 15 degree grade",
                    "revision_sha256": "a" * 64,
                },
                "hazards": [
                    {
                        "entity_id": str(hazard_id),
                        "name": "Vehicle rollover",
                        "revision_sha256": "b" * 64,
                    }
                ],
                "method": "test",
                "metric": {
                    "name": "maximum_roll_deg",
                    "maximum": 15.0,
                    "value": 14.5,
                    "passed": status == "passed",
                },
                "evidence": {"file_id": str(uuid.uuid4()), "sha256": "c" * 64},
                "snapshot_age_seconds": 60.0,
                "maximum_snapshot_age_seconds": 3600.0,
            }
        ],
        "decision_effect": "evidence_only",
        "closure": {"status": "requires_human_disposition", "automatic": False},
    }
    return assessment, requirement_id, hazard_id


def _run(assessment: dict) -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        project_branch_id=None,
        result={
            "resource_task": {
                "external_task": {"verification_assessment": assessment}
            }
        },
    )


def _append(monkeypatch, *, assessment_status: str = "passed", refresh="current"):
    assessment, requirement_id, hazard_id = _assessment(status=assessment_status)
    run = _run(assessment)
    session = MagicMock()
    session.exec.return_value.first.return_value = None
    monkeypatch.setattr(
        "backend.modules.ontology.operations.external_task_verification_dispositions."
        "current_verification_refresh",
        lambda _session, *, run: {"status": refresh, "reasons": []},
    )
    row, created = append_verification_disposition(
        session,
        run=run,
        request_id=uuid.uuid4(),
        criterion_id="REQ-GRADE-001.roll-envelope",
        decision="accept",
        rationale="The governed test supports this exact 15 degree envelope.",
        close_requirement=True,
        close_hazard_ids=[hazard_id],
        reviewer_id=uuid.uuid4(),
        authority={
            "capability": "operation.run.approve",
            "principal_kind": "user",
            "authentication": "interactive_session",
        },
    )
    return row, created, assessment, requirement_id, hazard_id


def test_human_acceptance_can_close_only_bound_requirement_and_hazard(monkeypatch) -> None:
    row, created, assessment, requirement_id, hazard_id = _append(monkeypatch)

    assert created is True
    assert row.assessment_sha256 == assessment_sha256(assessment)
    assert row.closures == [
        {
            "subject_kind": "requirement",
            "entity_id": str(requirement_id),
            "revision_sha256": "a" * 64,
            "status": "verified",
        },
        {
            "subject_kind": "hazard",
            "entity_id": str(hazard_id),
            "revision_sha256": "b" * 64,
            "status": "closed",
        },
    ]


@pytest.mark.parametrize(
    ("assessment_status", "refresh", "message"),
    [
        ("failed", "current", "only passing"),
        ("passed", "refresh_required", "stale verification"),
    ],
)
def test_failed_or_stale_evidence_cannot_be_accepted(
    monkeypatch,
    assessment_status: str,
    refresh: str,
    message: str,
) -> None:
    with pytest.raises(OperationValidationError, match=message):
        _append(monkeypatch, assessment_status=assessment_status, refresh=refresh)


def test_service_layer_rejects_noninteractive_authority() -> None:
    assessment, _requirement_id, _hazard_id = _assessment()

    with pytest.raises(OperationValidationError, match="interactive human"):
        append_verification_disposition(
            MagicMock(),
            run=_run(assessment),
            request_id=uuid.uuid4(),
            criterion_id="REQ-GRADE-001.roll-envelope",
            decision="accept",
            rationale="Automated evidence must not become approval.",
            close_requirement=False,
            close_hazard_ids=[],
            reviewer_id=uuid.uuid4(),
            authority={
                "capability": "operation.run.approve",
                "principal_kind": "service_account",
                "authentication": "api_key",
            },
        )


def test_unbound_hazard_cannot_be_closed(monkeypatch) -> None:
    assessment, _requirement_id, _hazard_id = _assessment()
    run = _run(assessment)
    monkeypatch.setattr(
        "backend.modules.ontology.operations.external_task_verification_dispositions."
        "current_verification_refresh",
        lambda _session, *, run: {"status": "current", "reasons": []},
    )

    with pytest.raises(OperationValidationError, match="bound to the criterion"):
        append_verification_disposition(
            MagicMock(),
            run=run,
            request_id=uuid.uuid4(),
            criterion_id="REQ-GRADE-001.roll-envelope",
            decision="accept",
            rationale="Close an unbound hazard.",
            close_requirement=False,
            close_hazard_ids=[uuid.uuid4()],
            reviewer_id=uuid.uuid4(),
            authority={
                "capability": "operation.run.approve",
                "principal_kind": "user",
                "authentication": "interactive_session",
            },
        )


def test_malformed_hazard_binding_fails_closed() -> None:
    assessment, _requirement_id, _hazard_id = _assessment()
    assessment["criteria"][0]["hazards"][0]["entity_id"] = "not-a-uuid"

    with pytest.raises(OperationValidationError, match="hazard bindings are malformed"):
        append_verification_disposition(
            MagicMock(),
            run=_run(assessment),
            request_id=uuid.uuid4(),
            criterion_id="REQ-GRADE-001.roll-envelope",
            decision="accept",
            rationale="Malformed bindings may not be dispositioned.",
            close_requirement=False,
            close_hazard_ids=[],
            reviewer_id=uuid.uuid4(),
            authority={
                "capability": "operation.run.approve",
                "principal_kind": "user",
                "authentication": "interactive_session",
            },
        )


def test_exact_retry_returns_recorded_decision_even_after_evidence_becomes_stale(
    monkeypatch,
) -> None:
    assessment, _requirement_id, _hazard_id = _assessment()
    run = _run(assessment)
    request_id = uuid.uuid4()
    reviewer_id = uuid.uuid4()
    recorded = EngineeringVerificationDisposition(
        tenant_id=run.tenant_id,
        project_id=run.project_id,
        operation_run_id=run.id,
        criterion_id="REQ-GRADE-001.roll-envelope",
        request_id=request_id,
        assessment_sha256=assessment_sha256(assessment),
        decision="accept",
        rationale="Accepted against the governed evidence basis.",
        closures=[],
        authority={
            "capability": "operation.run.approve",
            "principal_kind": "user",
            "authentication": "interactive_session",
        },
        reviewer_id=reviewer_id,
    )
    session = MagicMock()
    session.exec.return_value.first.return_value = recorded
    refresh = MagicMock(side_effect=AssertionError("retry must not re-evaluate freshness"))
    monkeypatch.setattr(
        "backend.modules.ontology.operations.external_task_verification_dispositions."
        "current_verification_refresh",
        refresh,
    )

    row, created = append_verification_disposition(
        session,
        run=run,
        request_id=request_id,
        criterion_id="REQ-GRADE-001.roll-envelope",
        decision="accept",
        rationale="Accepted against the governed evidence basis.",
        close_requirement=False,
        close_hazard_ids=[],
        reviewer_id=reviewer_id,
        authority={
            "capability": "operation.run.approve",
            "principal_kind": "user",
            "authentication": "interactive_session",
        },
    )

    assert row is recorded
    assert created is False
    refresh.assert_not_called()


def test_traceability_correlates_requirement_test_evidence_and_disposition() -> None:
    assessment, requirement_id, _hazard_id = _assessment()
    disposition = EngineeringVerificationDisposition(
        tenant_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        operation_run_id=uuid.uuid4(),
        criterion_id="REQ-GRADE-001.roll-envelope",
        request_id=uuid.uuid4(),
        assessment_sha256=assessment_sha256(assessment),
        decision="accept",
        rationale="Accepted by the responsible engineer.",
        closures=[
            {
                "subject_kind": "requirement",
                "entity_id": str(requirement_id),
                "revision_sha256": "a" * 64,
                "status": "verified",
            }
        ],
        authority={"capability": "operation.run.approve"},
        reviewer_id=uuid.uuid4(),
        decided_at=datetime(2026, 9, 20, 4, tzinfo=timezone.utc),
    )

    traceability = build_verification_traceability(
        assessment=assessment,
        refresh={"status": "current", "reasons": []},
        dispositions=[disposition],
    )

    assert traceability["status"] == "verified"
    assert traceability["counts"] == {"verified": 1}
    row = traceability["criteria"][0]
    assert row["requirement"]["entity_id"] == str(requirement_id)
    assert row["test"]["metric"]["maximum"] == 15.0
    assert row["test"]["evidence"]["sha256"] == "c" * 64
    assert row["disposition"]["decision"] == "accept"


def test_refresh_invalidates_effective_closure_without_deleting_history() -> None:
    assessment, _requirement_id, _hazard_id = _assessment()
    disposition = SimpleNamespace(
        id=uuid.uuid4(),
        request_id=uuid.uuid4(),
        criterion_id="REQ-GRADE-001.roll-envelope",
        assessment_sha256=assessment_sha256(assessment),
        decision="accept",
        rationale="Accepted against the previous evidence basis.",
        closures=[{"subject_kind": "requirement", "status": "verified"}],
        authority={"capability": "operation.run.approve"},
        reviewer_id=uuid.uuid4(),
        decided_at=datetime(2026, 9, 20, 4, tzinfo=timezone.utc),
    )

    traceability = build_verification_traceability(
        assessment=assessment,
        refresh={"status": "refresh_required", "reasons": [{"reason": "hazard_revised"}]},
        dispositions=[disposition],
    )

    assert traceability["status"] == "refresh_required"
    assert traceability["criteria"][0]["status"] == "refresh_required"
    assert traceability["criteria"][0]["disposition"]["id"] == str(disposition.id)
