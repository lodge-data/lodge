"""Shared contracts for transform operation registries."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

RAW_TRANSFORM_KINDS = frozenset({"sql", "python"})

OPERATION_KIND_CODE = "code"


@dataclass(frozen=True)
class TransformOperationSpec:
    """Public metadata for one transform operation family."""

    kind: str
    label: str
    description: str
    managed_execution: bool
    allowed_transform_kinds: tuple[str, ...]
    config_schema: dict[str, Any]


class TransformOperationValidationError(ValueError):
    """Raised when operation_kind/config/inputs do not satisfy the registry."""


__all__ = [
    "OPERATION_KIND_CODE",
    "RAW_TRANSFORM_KINDS",
    "TransformOperationSpec",
    "TransformOperationValidationError",
]
