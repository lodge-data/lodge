from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from backend.modules.ontology.operations.errors import OperationValidationError
from backend.modules.ontology.operations.external_task_verification import (
    bind_verification_criteria,
    build_verification_assessment,
    failed_verification_criterion_ids,
    parse_verification_criteria,
)


def _config(requirement_id: uuid.UUID) -> dict:
    return {
        "result_metric_requirements": [
            {
                "name": "maximum_roll_deg",
                "display_name": "Maximum roll angle",
                "unit": "deg",
                "maximum": 15.0,
            }
        ],
        "verification_criteria": [
            {
                "criterion_id": "REQ-GRADE-001.roll-envelope",
                "requirement_entity_id": str(requirement_id),
                "metric_name": "maximum_roll_deg",
                "method": "test",
                "evidence_output_name": "roll_trace",
                "maximum_snapshot_age_seconds": 3600,
            }
        ],
    }


def _metric_evaluation(*, passed: bool = True) -> dict:
    return {
        "schema": "lodge.external-task-metric-evaluation.v1",
        "status": "passed" if passed else "failed",
        "metrics": [
            {
                "name": "maximum_roll_deg",
                "display_name": "Maximum roll angle",
                "unit": "deg",
                "maximum": 15.0,
                "value": 14.5 if passed else 15.1,
                "passed": passed,
            }
        ],
    }


def _bound_criterion(requirement_id: uuid.UUID) -> dict:
    return {
        **parse_verification_criteria(_config(requirement_id))[0],
        "requirement": {
            "entity_id": str(requirement_id),
            "name": "Retain operation on a 15 degree grade",
            "entity_type": "requirement",
            "revision_sha256": "b" * 64,
            "updated_at": "2026-09-19T12:00:00+00:00",
        },
    }


def _context(captured_at: datetime) -> tuple[SimpleNamespace, SimpleNamespace, SimpleNamespace]:
    run = SimpleNamespace(id=uuid.uuid4())
    model = SimpleNamespace(id=uuid.uuid4())
    snapshot = SimpleNamespace(
        id=uuid.uuid4(),
        content_hash="a" * 64,
        snapshot={"captured_at": captured_at.isoformat()},
    )
    return run, model, snapshot


def _evidence() -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid.uuid4(),
        filename="roll-trace.parquet",
        content_type="application/octet-stream",
        size_bytes=4096,
        content_hash="c" * 64,
    )


def test_verification_criterion_requires_explicit_requirement_metric_method_and_evidence() -> None:
    requirement_id = uuid.uuid4()

    assert parse_verification_criteria(_config(requirement_id)) == [
        {
            "criterion_id": "REQ-GRADE-001.roll-envelope",
            "requirement_entity_id": str(requirement_id),
            "metric_name": "maximum_roll_deg",
            "method": "test",
            "evidence_output_name": "roll_trace",
            "hazard_entity_ids": [],
            "maximum_snapshot_age_seconds": 3600.0,
        }
    ]


def test_verification_criterion_binds_explicit_hazards() -> None:
    config = _config(uuid.uuid4())
    hazard_ids = [uuid.uuid4(), uuid.uuid4()]
    config["verification_criteria"][0]["hazard_entity_ids"] = [
        str(value) for value in hazard_ids
    ]

    criterion = parse_verification_criteria(config)[0]

    assert criterion["hazard_entity_ids"] == [str(value) for value in hazard_ids]


@pytest.mark.parametrize(
    "hazard_ids",
    [["not-a-uuid"], [str(uuid.UUID(int=1)), str(uuid.UUID(int=1))]],
)
def test_invalid_hazard_bindings_are_rejected(hazard_ids: list[str]) -> None:
    config = _config(uuid.uuid4())
    config["verification_criteria"][0]["hazard_entity_ids"] = hazard_ids

    with pytest.raises(OperationValidationError, match="hazard_entity_ids"):
        parse_verification_criteria(config)


def test_one_measured_metric_may_support_multiple_requirement_criteria() -> None:
    config = _config(uuid.uuid4())
    second = dict(config["verification_criteria"][0])
    second["criterion_id"] = "REQ-SAFETY-002.roll-envelope"
    second["requirement_entity_id"] = str(uuid.uuid4())
    config["verification_criteria"].append(second)

    criteria = parse_verification_criteria(config)

    assert [row["metric_name"] for row in criteria] == [
        "maximum_roll_deg",
        "maximum_roll_deg",
    ]


def test_verification_criteria_are_bounded() -> None:
    config = _config(uuid.uuid4())
    template = config["verification_criteria"][0]
    config["verification_criteria"] = [
        {
            **template,
            "criterion_id": f"REQ-GRADE-{index:03d}.roll-envelope",
            "requirement_entity_id": str(uuid.uuid4()),
        }
        for index in range(33)
    ]

    with pytest.raises(OperationValidationError, match="at most 32"):
        parse_verification_criteria(config)


def test_malformed_metric_declarations_are_not_treated_as_configured_metrics() -> None:
    config = _config(uuid.uuid4())
    config["result_metric_requirements"].insert(0, "malformed")

    criteria = parse_verification_criteria(config)

    assert criteria[0]["metric_name"] == "maximum_roll_deg"


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"metric_name": "self_reported_pass"}, "configured result metric"),
        ({"method": "guess"}, "method must be one of"),
        ({"evidence_output_name": ""}, "evidence_output_name is invalid"),
        ({"maximum_snapshot_age_seconds": 0}, "must be between 1 and 31536000"),
    ],
)
def test_invalid_verification_criterion_is_rejected(change: dict, message: str) -> None:
    config = _config(uuid.uuid4())
    config["verification_criteria"][0].update(change)

    with pytest.raises(OperationValidationError, match=message):
        parse_verification_criteria(config)


def test_requirement_revision_is_bound_in_project_and_branch_scope() -> None:
    requirement_id = uuid.uuid4()
    tenant_id = uuid.uuid4()
    project_id = uuid.uuid4()
    run = SimpleNamespace(
        tenant_id=tenant_id,
        project_id=project_id,
        project_branch_id=None,
    )
    entity = SimpleNamespace(
        id=requirement_id,
        tenant_id=tenant_id,
        project_id=project_id,
        project_branch_id=None,
        archived_at=None,
        canonical_name="Retain operation on a 15 degree grade",
        entity_type="requirement",
        properties={"maximum_grade_deg": 15},
        review_status="accepted",
        updated_at=datetime(2026, 9, 19, 12, tzinfo=timezone.utc),
    )
    session = MagicMock()
    session.get.return_value = entity

    bound = bind_verification_criteria(session, run=run, config=_config(requirement_id))

    assert bound[0]["requirement"]["entity_id"] == str(requirement_id)
    assert len(bound[0]["requirement"]["revision_sha256"]) == 64


def test_cross_project_requirement_cannot_be_bound() -> None:
    requirement_id = uuid.uuid4()
    run = SimpleNamespace(
        tenant_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        project_branch_id=None,
    )
    session = MagicMock()
    session.get.return_value = SimpleNamespace(
        project_id=uuid.uuid4(),
        tenant_id=run.tenant_id,
        project_branch_id=None,
        archived_at=None,
    )

    with pytest.raises(OperationValidationError, match="requirement is unavailable"):
        bind_verification_criteria(session, run=run, config=_config(requirement_id))


def test_pass_is_evidence_only_and_still_requires_human_disposition() -> None:
    now = datetime(2026, 9, 19, 13, tzinfo=timezone.utc)
    requirement_id = uuid.uuid4()
    run, model, snapshot = _context(now - timedelta(minutes=5))

    assessment = build_verification_assessment(
        criteria=[_bound_criterion(requirement_id)],
        metric_evaluation=_metric_evaluation(),
        evidence_files={"roll_trace": _evidence()},
        run=run,
        model=model,
        snapshot=snapshot,
        evaluated_at=now,
    )

    assert assessment is not None
    assert assessment["status"] == "passed"
    assert assessment["basis"] == {
        "site_model_id": str(model.id),
        "world_snapshot_id": str(snapshot.id),
        "world_snapshot_sha256": "a" * 64,
        "world_snapshot_captured_at": snapshot.snapshot["captured_at"],
    }
    assert assessment["criteria"][0]["metric"]["maximum"] == 15.0
    assert assessment["criteria"][0]["evidence"]["sha256"] == "c" * 64
    assert assessment["decision_effect"] == "evidence_only"
    assert assessment["closure"] == {
        "status": "requires_human_disposition",
        "automatic": False,
    }
    assert failed_verification_criterion_ids(assessment) == []


def test_stale_snapshot_fails_closed_even_when_metric_passes() -> None:
    now = datetime(2026, 9, 19, 13, tzinfo=timezone.utc)
    requirement_id = uuid.uuid4()
    run, model, snapshot = _context(now - timedelta(hours=2))

    assessment = build_verification_assessment(
        criteria=[_bound_criterion(requirement_id)],
        metric_evaluation=_metric_evaluation(),
        evidence_files={"roll_trace": _evidence()},
        run=run,
        model=model,
        snapshot=snapshot,
        evaluated_at=now,
    )

    assert assessment is not None
    assert assessment["status"] == "indeterminate"
    assert assessment["criteria"][0]["reasons"] == ["world_snapshot_stale"]
    assert failed_verification_criterion_ids(assessment) == [
        "REQ-GRADE-001.roll-envelope"
    ]


def test_missing_governed_evidence_fails_closed() -> None:
    now = datetime(2026, 9, 19, 13, tzinfo=timezone.utc)
    requirement_id = uuid.uuid4()
    run, model, snapshot = _context(now)

    assessment = build_verification_assessment(
        criteria=[_bound_criterion(requirement_id)],
        metric_evaluation=_metric_evaluation(),
        evidence_files={},
        run=run,
        model=model,
        snapshot=snapshot,
        evaluated_at=now,
    )

    assert assessment is not None
    assert assessment["status"] == "indeterminate"
    assert assessment["criteria"][0]["reasons"] == ["governed_evidence_missing"]
