"""Build bounded comparisons from governed external-task operation results."""

from __future__ import annotations

import math
import re
import uuid
from collections.abc import Sequence
from typing import Any

from backend.modules.ontology.operations.errors import OperationValidationError
from backend.modules.ontology.operations.external_task_result_metrics import (
    MAX_RESULT_METRICS,
    RESULT_METRIC_EVALUATION_SCHEMA,
)
from backend.modules.ontology.operations.external_task_spatial_outcome import SpatialOutcome

COMPARISON_SCHEMA = "lodge.external-task-outcome-comparison.v1"
COMPARISON_CONTROL_SCHEMA = "lodge.external-task-comparison-control.v1"
COMPARISON_CONTROL_AUDIT_SCHEMA = "lodge.external-task-comparison-control-audit.v1"
MAX_COMPARISON_ALTERNATIVES = 4
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_METRIC_NAME = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
_TERMINAL_RUN_STATUSES = {"succeeded", "failed"}
COMPARISON_CONTROL_HASH_FIELDS = (
    "task_contract_sha256",
    "initial_state_sha256",
    "world_materialization_sha256",
    "physics_contract_sha256",
    "collision_contract_sha256",
    "sensor_contract_sha256",
    "timing_contract_sha256",
    "safety_contract_sha256",
    "acceptance_contract_sha256",
)


def compare_external_task_outcomes(runs: Sequence[Any]) -> dict[str, Any]:
    """Compare selected alternate futures without claiming an automatic winner."""

    if not 2 <= len(runs) <= MAX_COMPARISON_ALTERNATIVES:
        raise OperationValidationError(
            f"external task comparison requires between 2 and {MAX_COMPARISON_ALTERNATIVES} runs"
        )
    if len({run.id for run in runs}) != len(runs):
        raise OperationValidationError("external task comparison run IDs must be unique")
    _require_equal_scope(runs)

    alternatives = [_alternative(run) for run in runs]
    snapshot_ids = {row["world_snapshot"]["id"] for row in alternatives}
    snapshot_hashes = {row["world_snapshot"]["sha256"] for row in alternatives}
    site_model_ids = {row["site_model_id"] for row in alternatives}
    if len(snapshot_ids) != 1 or len(snapshot_hashes) != 1:
        raise OperationValidationError(
            "external task comparison requires one identical immutable world snapshot"
        )
    if len(site_model_ids) != 1:
        raise OperationValidationError("external task comparison requires one site model")

    definitions: dict[str, tuple[str, str]] = {}
    metric_counts: dict[str, int] = {}
    for alternative in alternatives:
        for metric in alternative["metrics"]:
            identity = (metric["display_name"], metric["unit"])
            existing = definitions.setdefault(metric["name"], identity)
            if existing != identity:
                raise OperationValidationError(
                    f"external task comparison metric {metric['name']!r} changed meaning or unit"
                )
            metric_counts[metric["name"]] = metric_counts.get(metric["name"], 0) + 1

    shared_metrics = [
        {"name": name, "display_name": definitions[name][0], "unit": definitions[name][1]}
        for name in sorted(metric_counts)
        if metric_counts[name] >= 2
    ]
    task_types = sorted({row["task_type"] for row in alternatives})
    return {
        "schema": COMPARISON_SCHEMA,
        "world_snapshot": alternatives[0]["world_snapshot"],
        "site_model_id": alternatives[0]["site_model_id"],
        "target_entity_id": str(runs[0].target_entity_id),
        "task_types": task_types,
        "same_task_type": len(task_types) == 1,
        "shared_metrics": shared_metrics,
        "control_audit": _control_audit(alternatives),
        "alternatives": alternatives,
    }


def _require_equal_scope(runs: Sequence[Any]) -> None:
    fields = ("project_id", "project_branch_id", "target_entity_id")
    mismatched = [field for field in fields if len({getattr(run, field) for run in runs}) != 1]
    if mismatched:
        raise OperationValidationError(
            "external task comparison runs differ in governed scope: " + ", ".join(mismatched)
        )


def _alternative(run: Any) -> dict[str, Any]:
    if run.status not in _TERMINAL_RUN_STATUSES:
        raise OperationValidationError(
            f"operation run {run.id} is not terminal and cannot be compared"
        )
    external = _external_result(run)
    snapshot_id = _uuid(external.get("world_snapshot_id"), "world snapshot ID")
    snapshot_hash = _sha256(external.get("world_snapshot_hash"), "world snapshot hash")
    site_model_id = _uuid(external.get("site_model_id"), "site model ID")
    task_type = _bounded_text(external.get("task_type"), "task type", maximum=128)
    task_id = _bounded_text(external.get("task_id"), "task ID", maximum=256)
    controller = external.get("result")
    if not isinstance(controller, dict):
        raise OperationValidationError("external task comparison requires a complete result")
    spatial_outcome = _spatial_outcome(external.get("spatial_outcome"))
    metrics, metric_status = _evaluated_metrics(external.get("result_metric_evaluation"))
    return {
        "operation_run_id": str(run.id),
        "operation_type_id": str(run.operation_type_id),
        "operation_name": getattr(run, "operation_name", None),
        "operation_display_name": getattr(run, "operation_display_name", None),
        "status": run.status,
        "task_type": task_type,
        "task_id": task_id,
        "world_snapshot": {"id": snapshot_id, "sha256": snapshot_hash},
        "site_model_id": site_model_id,
        "metric_evaluation_status": metric_status,
        "metrics": metrics,
        "spatial_outcome": spatial_outcome,
        "controller": _controller_summary(controller),
        "policy": _policy_summary(controller.get("policy")),
        "inference_count": _optional_count(controller.get("inference_count")),
        "evidence_manifest_sha256": _optional_sha256(
            controller.get("evidence_manifest_sha256"), "evidence manifest"
        ),
        "comparison_control": _comparison_control(controller.get("comparison_control")),
    }


def _comparison_control(value: object) -> dict[str, str] | None:
    if value is None:
        return None
    if not isinstance(value, dict) or set(value) != {
        "schema",
        *COMPARISON_CONTROL_HASH_FIELDS,
    }:
        raise OperationValidationError(
            "external task comparison has invalid controlled-experiment provenance"
        )
    if value.get("schema") != COMPARISON_CONTROL_SCHEMA:
        raise OperationValidationError(
            "external task comparison has invalid controlled-experiment provenance"
        )
    return {
        "schema": COMPARISON_CONTROL_SCHEMA,
        **{
            field: _sha256(value[field], field.replace("_", " "))
            for field in COMPARISON_CONTROL_HASH_FIELDS
        },
    }


def _control_audit(alternatives: Sequence[dict[str, Any]]) -> dict[str, Any]:
    missing = [row["operation_run_id"] for row in alternatives if row["comparison_control"] is None]
    if missing:
        return {
            "schema": COMPARISON_CONTROL_AUDIT_SCHEMA,
            "status": "incomplete",
            "controlled": False,
            "missing_operation_run_ids": missing,
            "different_dimensions": [],
        }
    different = [
        field
        for field in COMPARISON_CONTROL_HASH_FIELDS
        if len({row["comparison_control"][field] for row in alternatives}) != 1
    ]
    return {
        "schema": COMPARISON_CONTROL_AUDIT_SCHEMA,
        "status": "different" if different else "identical",
        "controlled": not different,
        "missing_operation_run_ids": [],
        "different_dimensions": different,
    }


def _external_result(run: Any) -> dict[str, Any]:
    result = run.result if isinstance(run.result, dict) else {}
    resource_task = result.get("resource_task")
    external = resource_task.get("external_task") if isinstance(resource_task, dict) else None
    if not isinstance(external, dict) or external.get("execution_kind") != "external_spatial_task":
        raise OperationValidationError(
            f"operation run {run.id} has no governed external-task outcome"
        )
    return external


def _evaluated_metrics(value: object) -> tuple[list[dict[str, Any]], str | None]:
    if value is None:
        return [], None
    if not isinstance(value, dict) or value.get("schema") != RESULT_METRIC_EVALUATION_SCHEMA:
        raise OperationValidationError("external task comparison has an invalid metric evaluation")
    status = value.get("status")
    rows = value.get("metrics")
    if status not in {"passed", "failed"} or not isinstance(rows, list):
        raise OperationValidationError("external task comparison has an invalid metric evaluation")
    if len(rows) > MAX_RESULT_METRICS:
        raise OperationValidationError("external task comparison has too many evaluated metrics")
    metrics = [_metric(row) for row in rows]
    if len({row["name"] for row in metrics}) != len(metrics):
        raise OperationValidationError("external task comparison repeats an evaluated metric")
    return metrics, status


def _metric(value: object) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise OperationValidationError("external task comparison has a malformed metric")
    allowed = {"name", "display_name", "unit", "minimum", "maximum", "value", "passed"}
    if set(value) - allowed:
        raise OperationValidationError("external task comparison has a malformed metric")
    name = _bounded_text(value.get("name"), "metric name", maximum=64)
    if not _METRIC_NAME.fullmatch(name):
        raise OperationValidationError("external task comparison metric name is invalid")
    display_name = _bounded_text(value.get("display_name"), "metric display name", maximum=128)
    unit = _bounded_text(value.get("unit"), "metric unit", maximum=32)
    passed = value.get("passed")
    if not isinstance(passed, bool):
        raise OperationValidationError("external task comparison metric pass state is invalid")
    result: dict[str, Any] = {
        "name": name,
        "display_name": display_name,
        "unit": unit,
        "value": _finite(value.get("value"), f"metric {name!r} value"),
        "passed": passed,
    }
    for bound in ("minimum", "maximum"):
        if bound in value:
            result[bound] = _finite(value[bound], f"metric {name!r} {bound}")
    return result


def _spatial_outcome(value: object) -> dict[str, Any]:
    if value is None:
        raise OperationValidationError(
            "external task comparison requires a complete spatial outcome"
        )
    try:
        return SpatialOutcome.model_validate(value).model_dump(mode="json", by_alias=True)
    except ValueError as exc:
        raise OperationValidationError(
            "external task comparison has an invalid spatial outcome"
        ) from exc


def _policy_summary(value: object) -> dict[str, str] | None:
    if value is None:
        return None
    if not isinstance(value, dict) or set(value) != {
        "name",
        "version",
        "checkpoint_sha256",
        "configuration_sha256",
    }:
        raise OperationValidationError("external task comparison has invalid policy provenance")
    return {
        "name": _bounded_text(value["name"], "policy name", maximum=128),
        "version": _bounded_text(value["version"], "policy version", maximum=128),
        "checkpoint_sha256": _sha256(value["checkpoint_sha256"], "policy checkpoint"),
        "configuration_sha256": _sha256(value["configuration_sha256"], "policy configuration"),
    }


def _controller_summary(value: dict[str, Any]) -> dict[str, str | None] | None:
    name = value.get("controller")
    if name is None:
        return None
    version = value.get("controller_version")
    return {
        "name": _bounded_text(name, "controller name", maximum=128),
        "version": (
            _bounded_text(version, "controller version", maximum=128)
            if version is not None
            else None
        ),
    }


def _optional_count(value: object) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 1_000_000:
        raise OperationValidationError("external task comparison inference count is invalid")
    return value


def _optional_sha256(value: object, label: str) -> str | None:
    return None if value is None else _sha256(value, label)


def _sha256(value: object, label: str) -> str:
    if not isinstance(value, str) or not _SHA256.fullmatch(value):
        raise OperationValidationError(f"external task comparison {label} is invalid")
    return value


def _uuid(value: object, label: str) -> str:
    try:
        return str(uuid.UUID(str(value)))
    except (TypeError, ValueError) as exc:
        raise OperationValidationError(f"external task comparison {label} is invalid") from exc


def _bounded_text(value: object, label: str, *, maximum: int) -> str:
    if not isinstance(value, str) or not 1 <= len(value) <= maximum:
        raise OperationValidationError(f"external task comparison {label} is invalid")
    return value


def _finite(value: object, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise OperationValidationError(f"external task comparison {label} must be numeric")
    number = float(value)
    if not math.isfinite(number):
        raise OperationValidationError(f"external task comparison {label} must be finite")
    return number


__all__ = [
    "COMPARISON_CONTROL_AUDIT_SCHEMA",
    "COMPARISON_CONTROL_HASH_FIELDS",
    "COMPARISON_CONTROL_SCHEMA",
    "COMPARISON_SCHEMA",
    "MAX_COMPARISON_ALTERNATIVES",
    "compare_external_task_outcomes",
]
