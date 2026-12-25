"""Evaluate executor-reported metrics against ontology-authored requirements."""

from __future__ import annotations

import math
import re
from typing import Any

from backend.modules.ontology.operations.errors import OperationValidationError

RESULT_METRIC_EVALUATION_SCHEMA = "lodge.external-task-metric-evaluation.v1"
MAX_RESULT_METRICS = 32
_METRIC_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9_.:-]{0,63}$")


def parse_result_metric_requirements(config: dict[str, Any]) -> list[dict[str, Any]]:
    raw = config.get("result_metric_requirements", [])
    if not isinstance(raw, list):
        raise OperationValidationError("external_task result_metric_requirements must be a list")
    if len(raw) > MAX_RESULT_METRICS:
        raise OperationValidationError(
            f"external_task supports at most {MAX_RESULT_METRICS} result metrics"
        )
    requirements: list[dict[str, Any]] = []
    names: set[str] = set()
    for index, value in enumerate(raw):
        prefix = f"external_task result_metric_requirements[{index}]"
        if not isinstance(value, dict) or set(value) - {
            "name",
            "display_name",
            "unit",
            "minimum",
            "maximum",
        }:
            raise OperationValidationError(f"{prefix} has an invalid shape")
        name = value.get("name")
        display_name = value.get("display_name")
        unit = value.get("unit")
        if not isinstance(name, str) or not _METRIC_NAME.fullmatch(name) or name in names:
            raise OperationValidationError(f"{prefix}.name must be valid and unique")
        if not isinstance(display_name, str) or not 1 <= len(display_name.strip()) <= 128:
            raise OperationValidationError(
                f"{prefix}.display_name must contain between 1 and 128 characters"
            )
        if not isinstance(unit, str) or not 1 <= len(unit.strip()) <= 32:
            raise OperationValidationError(
                f"{prefix}.unit must contain between 1 and 32 characters"
            )
        minimum = _optional_finite_number(value.get("minimum"), f"{prefix}.minimum")
        maximum = _optional_finite_number(value.get("maximum"), f"{prefix}.maximum")
        if minimum is None and maximum is None:
            raise OperationValidationError(f"{prefix} requires a minimum or maximum")
        if minimum is not None and maximum is not None and minimum > maximum:
            raise OperationValidationError(f"{prefix}.minimum cannot exceed maximum")
        requirement: dict[str, Any] = {
            "name": name,
            "display_name": display_name.strip(),
            "unit": unit.strip(),
        }
        if minimum is not None:
            requirement["minimum"] = minimum
        if maximum is not None:
            requirement["maximum"] = maximum
        requirements.append(requirement)
        names.add(name)
    return requirements


def evaluate_result_metrics(
    result: dict[str, Any], config: dict[str, Any]
) -> dict[str, Any] | None:
    """Evaluate selected complete-result values without trusting executor pass flags."""

    requirements = parse_result_metric_requirements(config)
    if not requirements:
        return None
    raw_values = result.get("execution_metrics")
    if not isinstance(raw_values, dict) or len(raw_values) > MAX_RESULT_METRICS:
        raise OperationValidationError("external task execution_metrics must be a bounded object")
    values: dict[str, float] = {}
    for name, raw_value in raw_values.items():
        if not isinstance(name, str) or not _METRIC_NAME.fullmatch(name):
            raise OperationValidationError("external task returned an invalid metric name")
        values[name] = _finite_number(raw_value, f"external task metric {name!r}")
    missing = [
        requirement["name"] for requirement in requirements if requirement["name"] not in values
    ]
    if missing:
        raise OperationValidationError(
            f"external task omitted required result metrics: {', '.join(missing)}"
        )
    audits = []
    for requirement in requirements:
        value = values[requirement["name"]]
        passed = ("minimum" not in requirement or value >= requirement["minimum"]) and (
            "maximum" not in requirement or value <= requirement["maximum"]
        )
        audits.append({**requirement, "value": value, "passed": passed})
    return {
        "schema": RESULT_METRIC_EVALUATION_SCHEMA,
        "status": "passed" if all(row["passed"] for row in audits) else "failed",
        "metrics": audits,
    }


def failed_result_metric_names(evaluation: dict[str, Any] | None) -> list[str]:
    if evaluation is None:
        return []
    return [str(row["name"]) for row in evaluation["metrics"] if not row["passed"]]


def _optional_finite_number(value: object, label: str) -> float | None:
    return None if value is None else _finite_number(value, label)


def _finite_number(value: object, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise OperationValidationError(f"{label} must be numeric")
    number = float(value)
    if not math.isfinite(number):
        raise OperationValidationError(f"{label} must be finite")
    return number


__all__ = [
    "MAX_RESULT_METRICS",
    "RESULT_METRIC_EVALUATION_SCHEMA",
    "evaluate_result_metrics",
    "failed_result_metric_names",
    "parse_result_metric_requirements",
]
