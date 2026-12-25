from __future__ import annotations

import math
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from backend.modules.ontology.operations.errors import OperationValidationError
from backend.modules.ontology.operations.external_task_completion import (
    _checkpoint_rejected_result,
    complete_external_task,
)
from backend.modules.ontology.operations.external_task_result_metrics import (
    evaluate_result_metrics,
    failed_result_metric_names,
    parse_result_metric_requirements,
)


def _config() -> dict:
    return {
        "result_metric_requirements": [
            {
                "name": "goal_error_m",
                "display_name": "Final goal error",
                "unit": "m",
                "maximum": 0.2,
            },
            {
                "name": "clearance_m",
                "display_name": "Minimum clearance",
                "unit": "m",
                "minimum": 0.03,
                "maximum": 1.0,
            },
        ]
    }


def test_result_metrics_are_evaluated_from_ontology_requirements() -> None:
    evaluation = evaluate_result_metrics(
        {
            "execution_metrics": {
                "goal_error_m": 0.08,
                "clearance_m": 0.04,
                "unselected_diagnostic": 12,
            }
        },
        _config(),
    )

    assert evaluation == {
        "schema": "lodge.external-task-metric-evaluation.v1",
        "status": "passed",
        "metrics": [
            {
                "name": "goal_error_m",
                "display_name": "Final goal error",
                "unit": "m",
                "maximum": 0.2,
                "value": 0.08,
                "passed": True,
            },
            {
                "name": "clearance_m",
                "display_name": "Minimum clearance",
                "unit": "m",
                "minimum": 0.03,
                "maximum": 1.0,
                "value": 0.04,
                "passed": True,
            },
        ],
    }
    assert failed_result_metric_names(evaluation) == []


def test_failed_metrics_are_named_without_trusting_executor_status() -> None:
    evaluation = evaluate_result_metrics(
        {"execution_metrics": {"goal_error_m": 0.21, "clearance_m": 0.01}},
        _config(),
    )

    assert evaluation is not None
    assert evaluation["status"] == "failed"
    assert failed_result_metric_names(evaluation) == ["goal_error_m", "clearance_m"]


@pytest.mark.parametrize(
    ("requirements", "message"),
    [
        ("not-a-list", "must be a list"),
        (
            [{"name": "bad name", "display_name": "Bad", "unit": "m", "maximum": 1}],
            "valid and unique",
        ),
        (
            [{"name": "error", "display_name": "Error", "unit": "m"}],
            "requires a minimum or maximum",
        ),
        (
            [
                {
                    "name": "error",
                    "display_name": "Error",
                    "unit": "m",
                    "minimum": 2,
                    "maximum": 1,
                }
            ],
            "cannot exceed maximum",
        ),
        (
            [
                {
                    "name": f"metric_{index}",
                    "display_name": f"Metric {index}",
                    "unit": "count",
                    "maximum": 1,
                }
                for index in range(33)
            ],
            "at most 32 result metrics",
        ),
    ],
)
def test_invalid_metric_requirements_are_rejected(requirements: object, message: str) -> None:
    with pytest.raises(OperationValidationError, match=message):
        parse_result_metric_requirements({"result_metric_requirements": requirements})


@pytest.mark.parametrize(
    ("values", "message"),
    [
        ({"goal_error_m": 0.1}, "omitted required result metrics"),
        ({"goal_error_m": math.nan, "clearance_m": 0.04}, "must be finite"),
        ({"goal_error_m": True, "clearance_m": 0.04}, "must be numeric"),
        ({"bad name": 0.1, "clearance_m": 0.04}, "invalid metric name"),
        (
            {
                "goal_error_m": 0.1,
                "clearance_m": 0.04,
                **{f"metric_{index}": index for index in range(31)},
            },
            "bounded object",
        ),
    ],
)
def test_invalid_executor_metrics_are_rejected(values: dict, message: str) -> None:
    with pytest.raises(OperationValidationError, match=message):
        evaluate_result_metrics({"execution_metrics": values}, _config())


def test_unconfigured_metric_payload_is_not_treated_as_an_acceptance_evaluation() -> None:
    assert evaluate_result_metrics({"execution_metrics": {"duration_seconds": 3}}, {}) is None
    assert evaluate_result_metrics({}, {}) is None


def test_failed_metric_result_is_checkpointed_before_completion_rejects_it() -> None:
    root_id = uuid.uuid4()
    role_id = uuid.uuid4()
    run = SimpleNamespace(id=uuid.uuid4())
    model = SimpleNamespace(id=uuid.uuid4())
    snapshot = SimpleNamespace(id=uuid.uuid4(), content_hash="a" * 64)
    status = SimpleNamespace(
        result={
            "controller": "test-controller",
            "execution_metrics": {"goal_error_m": 0.4},
        }
    )
    config = {
        "endpoint_id": "test-endpoint",
        "task_type": "test.motion.v1",
        "result_metric_requirements": [
            {
                "name": "goal_error_m",
                "display_name": "Final goal error",
                "unit": "m",
                "maximum": 0.2,
            }
        ],
    }

    with (
        patch(
            "backend.modules.ontology.operations.external_task_completion._checkpoint_rejected_result"
        ) as checkpoint,
        patch(
            "backend.modules.ontology.operations.external_task_completion.parse_output_artifacts"
        ) as parse_outputs,
    ):
        with pytest.raises(OperationValidationError, match="goal_error_m"):
            complete_external_task(
                MagicMock(),
                client=MagicMock(),
                endpoint=SimpleNamespace(max_output_bytes=1024),
                status=status,
                run=run,
                model=model,
                root=SimpleNamespace(id=root_id),
                role_entities=(SimpleNamespace(id=role_id),),
                config=config,
                task_id=str(run.id),
                snapshot=snapshot,
                observation_count=0,
                observation_requirements=[],
                verification_criteria=[],
                input_artifacts=[],
                cancel_check=lambda: None,
            )

    rejected = checkpoint.call_args.kwargs["result"]
    assert rejected["result"] == status.result
    assert rejected["result_metric_evaluation"]["status"] == "failed"
    parse_outputs.assert_not_called()


def test_rejected_result_checkpoint_preserves_existing_resource_task_state() -> None:
    run = SimpleNamespace(
        id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        project_branch_id=None,
        result={"resource_task": {"roles": {"walker": [str(uuid.uuid4())]}}},
    )
    session = MagicMock()
    session.exec.return_value.first.return_value = None
    rejected = {"result_metric_evaluation": {"status": "failed"}}

    _checkpoint_rejected_result(session, run=run, result=rejected)

    assert run.result["resource_task"]["roles"]
    assert run.result["resource_task"]["external_task"] == rejected
    session.commit.assert_called_once_with()


def test_verified_completion_binds_governed_evidence_and_emits_refresh_event() -> None:
    now = datetime.now(timezone.utc)
    requirement_id = uuid.uuid4()
    run = SimpleNamespace(
        id=uuid.uuid4(),
        executed_by=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
    )
    model = SimpleNamespace(id=uuid.uuid4())
    snapshot = SimpleNamespace(
        id=uuid.uuid4(),
        content_hash="a" * 64,
        snapshot={"captured_at": now.isoformat(), "entities": []},
    )
    file = SimpleNamespace(
        id=uuid.uuid4(),
        filename="roll-trace.parquet",
        content_type="application/octet-stream",
        size_bytes=4096,
        content_hash="c" * 64,
    )
    declaration = {
        "name": "roll_trace",
        "filename": file.filename,
        "content_type": file.content_type,
        "size_bytes": file.size_bytes,
        "sha256": file.content_hash,
    }
    criterion = {
        "criterion_id": "REQ-GRADE-001.roll-envelope",
        "requirement_entity_id": str(requirement_id),
        "metric_name": "maximum_roll_deg",
        "method": "test",
        "evidence_output_name": "roll_trace",
        "requirement": {
            "entity_id": str(requirement_id),
            "name": "Retain operation on a 15 degree grade",
            "entity_type": "requirement",
            "revision_sha256": "b" * 64,
            "updated_at": now.isoformat(),
        },
    }
    status = SimpleNamespace(
        result={"execution_metrics": {"maximum_roll_deg": 14.5}}
    )
    config = {
        "endpoint_id": "test-endpoint",
        "task_type": "test.grade.v1",
        "result_metric_requirements": [
            {
                "name": "maximum_roll_deg",
                "display_name": "Maximum roll angle",
                "unit": "deg",
                "maximum": 15.0,
            }
        ],
    }

    with (
        patch(
            "backend.modules.ontology.operations.external_task_completion."
            "parse_output_artifacts",
            return_value=[declaration],
        ),
        patch(
            "backend.modules.ontology.operations.external_task_completion."
            "materialize_output_artifacts",
            return_value=[file],
        ),
        patch(
            "backend.modules.ontology.operations.external_task_completion."
            "project_external_reconstruction",
            return_value=None,
        ),
        patch(
            "backend.modules.ontology.operations.external_task_completion.emit_domain_event"
        ) as emit_event,
    ):
        result = complete_external_task(
            MagicMock(),
            client=MagicMock(),
            endpoint=SimpleNamespace(max_output_bytes=8192),
            status=status,
            run=run,
            model=model,
            root=SimpleNamespace(id=uuid.uuid4()),
            role_entities=(),
            config=config,
            task_id=str(run.id),
            snapshot=snapshot,
            observation_count=0,
            observation_requirements=[],
            verification_criteria=[criterion],
            input_artifacts=[],
            cancel_check=lambda: None,
        )

    assert result["verification_assessment"]["status"] == "passed"
    assert result["verification_assessment"]["decision_effect"] == "evidence_only"
    assert result["output_artifacts"][0]["sha256"] == "c" * 64
    assert emit_event.call_args.kwargs["verb"] == "ontology.verification.assessed"
    assert emit_event.call_args.kwargs["payload"]["criterion_ids"] == [
        "REQ-GRADE-001.roll-envelope"
    ]
