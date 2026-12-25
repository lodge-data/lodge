"""Transform operation metadata declarations."""

from __future__ import annotations

from backend.modules.transforms.operation_contracts import (
    OPERATION_KIND_CODE,
    TransformOperationSpec,
    TransformOperationValidationError,
)

_OPERATION_SPECS: dict[str, TransformOperationSpec] = {
    OPERATION_KIND_CODE: TransformOperationSpec(
        kind=OPERATION_KIND_CODE,
        label="Code",
        description="Operator-authored SQL or Python source code.",
        managed_execution=False,
        allowed_transform_kinds=("sql", "python"),
        config_schema={
            "type": "object",
            "additionalProperties": True,
            "properties": {},
        },
    ),
}


def list_operation_specs() -> tuple[TransformOperationSpec, ...]:
    return tuple(_OPERATION_SPECS[kind] for kind in sorted(_OPERATION_SPECS))


def get_operation_spec(operation_kind: str) -> TransformOperationSpec:
    try:
        return _OPERATION_SPECS[operation_kind]
    except KeyError as exc:
        known = ", ".join(sorted(_OPERATION_SPECS))
        raise TransformOperationValidationError(
            f"operation_kind must be one of: {known} (got {operation_kind!r})"
        ) from exc


__all__ = ["get_operation_spec", "list_operation_specs"]
