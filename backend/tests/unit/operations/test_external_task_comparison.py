from __future__ import annotations

import copy
import uuid
from types import SimpleNamespace

import pytest

from backend.modules.ontology.operations.external_task_comparison import (
    COMPARISON_CONTROL_AUDIT_SCHEMA,
    COMPARISON_CONTROL_HASH_FIELDS,
    COMPARISON_CONTROL_SCHEMA,
    COMPARISON_SCHEMA,
    compare_external_task_outcomes,
)

PROJECT_ID = uuid.UUID("40000000-0000-4000-8000-000000000001")
TENANT_ID = uuid.UUID("40000000-0000-4000-8000-000000000002")
BRANCH_ID = uuid.UUID("40000000-0000-4000-8000-000000000003")
TARGET_ID = uuid.UUID("40000000-0000-4000-8000-000000000004")
SNAPSHOT_ID = uuid.UUID("40000000-0000-4000-8000-000000000005")
MODEL_ID = uuid.UUID("40000000-0000-4000-8000-000000000006")
FRAME_ID = uuid.UUID("40000000-0000-4000-8000-000000000007")
SHA256 = "a" * 64


def _metric(value: float) -> dict:
    return {
        "name": "goal_error_m",
        "display_name": "Goal error",
        "unit": "m",
        "maximum": 0.05,
        "value": value,
        "passed": value <= 0.05,
    }


def _outcome(entity_id: uuid.UUID, *, x: float) -> dict:
    return {
        "schema": "lodge.spatial-outcome.v1",
        "frame_entity_id": str(FRAME_ID),
        "duration_seconds": 1.0,
        "trajectories": [
            {
                "entity_id": str(entity_id),
                "samples": [
                    {"offset_seconds": 0.0, "position_m": [0.0, 0.0, 0.0]},
                    {"offset_seconds": 1.0, "position_m": [x, 0.0, 0.0]},
                ],
            }
        ],
    }


def _run(
    index: int,
    *,
    task_type: str = "isaac.franka.learned_open_drawer.v1",
    metric_value: float = 0.04,
    comparison_control: dict | None = None,
) -> SimpleNamespace:
    run_id = uuid.UUID(f"40000000-0000-4000-8000-{100 + index:012d}")
    external = {
        "execution_kind": "external_spatial_task",
        "task_type": task_type,
        "task_id": f"task-{index}",
        "world_snapshot_id": str(SNAPSHOT_ID),
        "world_snapshot_hash": SHA256,
        "site_model_id": str(MODEL_ID),
        "result_metric_evaluation": {
            "schema": "lodge.external-task-metric-evaluation.v1",
            "status": "passed",
            "metrics": [_metric(metric_value)],
        },
        "spatial_outcome": _outcome(TARGET_ID, x=0.25 + index / 100),
        "result": {
            "policy": {
                "name": "nvidia-franka-open-drawer",
                "version": "isaac-sim-6.0.1-native-action-v1",
                "checkpoint_sha256": "b" * 64,
                "configuration_sha256": "c" * 64,
            },
            "inference_count": 300 + index,
            "evidence_manifest_sha256": "d" * 64,
            "comparison_control": comparison_control,
        },
    }
    return SimpleNamespace(
        id=run_id,
        project_id=PROJECT_ID,
        tenant_id=TENANT_ID,
        project_branch_id=BRANCH_ID,
        target_entity_id=TARGET_ID,
        operation_type_id=uuid.uuid5(PROJECT_ID, f"operation-{index}"),
        operation_name=f"alternative_{index}",
        operation_display_name=f"Alternative {index}",
        status="succeeded",
        result={"resource_task": {"external_task": external}},
    )


def test_compares_complete_same_snapshot_alternate_futures_without_picking_a_winner() -> None:
    learned = _run(1)
    deterministic = _run(2, task_type="isaac.franka.open_drawer.v1", metric_value=0.02)

    comparison = compare_external_task_outcomes([learned, deterministic])

    assert comparison["schema"] == COMPARISON_SCHEMA
    assert comparison["world_snapshot"] == {"id": str(SNAPSHOT_ID), "sha256": SHA256}
    assert comparison["target_entity_id"] == str(TARGET_ID)
    assert comparison["same_task_type"] is False
    assert comparison["task_types"] == [
        "isaac.franka.learned_open_drawer.v1",
        "isaac.franka.open_drawer.v1",
    ]
    assert comparison["shared_metrics"] == [
        {"name": "goal_error_m", "display_name": "Goal error", "unit": "m"}
    ]
    assert [row["metrics"][0]["value"] for row in comparison["alternatives"]] == [
        0.04,
        0.02,
    ]
    assert comparison["alternatives"][0]["spatial_outcome"]["trajectories"][0]["samples"][-1][
        "position_m"
    ] == [0.26, 0.0, 0.0]
    assert comparison["alternatives"][0]["inference_count"] == 301
    assert comparison["control_audit"] == {
        "schema": COMPARISON_CONTROL_AUDIT_SCHEMA,
        "status": "incomplete",
        "controlled": False,
        "missing_operation_run_ids": [str(learned.id), str(deterministic.id)],
        "different_dimensions": [],
    }
    assert "winner" not in comparison


def _control(seed: str = "e") -> dict[str, str]:
    return {
        "schema": COMPARISON_CONTROL_SCHEMA,
        **{field: seed * 64 for field in COMPARISON_CONTROL_HASH_FIELDS},
    }


def test_attests_only_identical_complete_experiment_controls() -> None:
    first = _run(1, comparison_control=_control())
    second = _run(
        2,
        task_type="isaac.franka.recorded_open_drawer.v1",
        comparison_control=_control(),
    )

    comparison = compare_external_task_outcomes([first, second])

    assert comparison["control_audit"] == {
        "schema": COMPARISON_CONTROL_AUDIT_SCHEMA,
        "status": "identical",
        "controlled": True,
        "missing_operation_run_ids": [],
        "different_dimensions": [],
    }
    assert comparison["alternatives"][0]["comparison_control"] == _control()
    assert comparison["same_task_type"] is False
    assert comparison["task_types"] == [
        "isaac.franka.learned_open_drawer.v1",
        "isaac.franka.recorded_open_drawer.v1",
    ]


def test_names_every_control_dimension_that_changed() -> None:
    first = _run(1, comparison_control=_control())
    changed = _control()
    changed["collision_contract_sha256"] = "f" * 64
    changed["timing_contract_sha256"] = "f" * 64
    second = _run(2, comparison_control=changed)

    comparison = compare_external_task_outcomes([first, second])

    assert comparison["control_audit"] == {
        "schema": COMPARISON_CONTROL_AUDIT_SCHEMA,
        "status": "different",
        "controlled": False,
        "missing_operation_run_ids": [],
        "different_dimensions": [
            "collision_contract_sha256",
            "timing_contract_sha256",
        ],
    }


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("schema", "lodge.external-task-comparison-control.v0", "provenance"),
        ("physics_contract_sha256", "not-a-hash", "physics contract sha256"),
    ],
)
def test_rejects_malformed_control_attestations(
    field: str,
    value: str,
    message: str,
) -> None:
    malformed = _control()
    malformed[field] = value

    with pytest.raises(ValueError, match=message):
        compare_external_task_outcomes(
            [_run(1, comparison_control=malformed), _run(2, comparison_control=_control())]
        )


@pytest.mark.parametrize(
    ("mutation", "message"),
    [
        (lambda run: setattr(run, "target_entity_id", uuid.uuid4()), "governed scope"),
        (
            lambda run: run.result["resource_task"]["external_task"].__setitem__(
                "world_snapshot_hash", "e" * 64
            ),
            "identical immutable world snapshot",
        ),
        (
            lambda run: run.result["resource_task"]["external_task"]["result_metric_evaluation"][
                "metrics"
            ][0].__setitem__("unit", "cm"),
            "changed meaning or unit",
        ),
        (
            lambda run: run.result["resource_task"]["external_task"]["spatial_outcome"][
                "trajectories"
            ][0]["samples"].pop(),
            "invalid spatial outcome",
        ),
        (
            lambda run: run.result["resource_task"]["external_task"].pop("spatial_outcome"),
            "complete spatial outcome",
        ),
        (
            lambda run: run.result["resource_task"]["external_task"]["result"][
                "policy"
            ].__setitem__("checkpoint_sha256", "not-a-hash"),
            "policy checkpoint is invalid",
        ),
    ],
)
def test_rejects_uncontrolled_or_malformed_comparisons(mutation, message) -> None:
    first = _run(1)
    second = copy.deepcopy(_run(2))
    mutation(second)

    with pytest.raises(ValueError, match=message):
        compare_external_task_outcomes([first, second])


def test_requires_unique_governed_external_task_results() -> None:
    run = _run(1)
    with pytest.raises(ValueError, match="unique"):
        compare_external_task_outcomes([run, run])

    invalid = _run(2)
    invalid.result = {}
    with pytest.raises(ValueError, match="no governed external-task outcome"):
        compare_external_task_outcomes([run, invalid])


def test_requires_terminal_operation_runs() -> None:
    pending = _run(1)
    pending.status = "executing"

    with pytest.raises(ValueError, match="not terminal"):
        compare_external_task_outcomes([pending, _run(2)])
