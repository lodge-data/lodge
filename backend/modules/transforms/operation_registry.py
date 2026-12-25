"""Public facade for transform operation-kind contracts.

``Transform.kind`` names the runtime that executes a transform. The raw code
runtimes are ``sql`` and ``python``; every transform carries
``operation_kind="code"``.
"""

from __future__ import annotations

from backend.modules.transforms.operation_config_normalization import (
    normalize_operation_config_shape,
)
from backend.modules.transforms.operation_contracts import (
    OPERATION_KIND_CODE,
    RAW_TRANSFORM_KINDS,
    TransformOperationSpec,
    TransformOperationValidationError,
)
from backend.modules.transforms.operation_specs import (
    get_operation_spec,
    list_operation_specs,
)

__all__ = [
    "OPERATION_KIND_CODE",
    "RAW_TRANSFORM_KINDS",
    "TransformOperationSpec",
    "TransformOperationValidationError",
    "get_operation_spec",
    "list_operation_specs",
    "normalize_operation_config_shape",
]
