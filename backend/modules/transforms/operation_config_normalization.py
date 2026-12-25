"""Normalize transform operation configs without database access."""

from __future__ import annotations

import copy
from typing import Any

from backend.modules.transforms.operation_contracts import (
    TransformOperationValidationError,
)
from backend.modules.transforms.operation_specs import get_operation_spec


def normalize_operation_config_shape(
    *,
    transform_kind: str,
    operation_kind: str,
    operation_config: dict[str, Any] | None,
) -> dict[str, Any]:
    """Validate and normalize operation config without DB access."""

    config = copy.deepcopy(operation_config or {})
    spec = get_operation_spec(operation_kind)
    if transform_kind not in spec.allowed_transform_kinds:
        raise TransformOperationValidationError(
            f"operation_kind={operation_kind!r} is not valid for transform.kind={transform_kind!r}"
        )
    return config


__all__ = ["normalize_operation_config_shape"]
