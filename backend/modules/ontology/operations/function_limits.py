"""Execution budget for an explicitly worker-backed operation function."""

from __future__ import annotations

from typing import Any

from backend.modules.ontology.operations.errors import OperationValidationError


def function_runtime_seconds(config: dict[str, Any]) -> int | None:
    value = config.get("max_runtime_seconds")
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or not 45 <= value <= 420:
        raise OperationValidationError(
            "function max_runtime_seconds must be an integer from 45 to 420"
        )
    return value
