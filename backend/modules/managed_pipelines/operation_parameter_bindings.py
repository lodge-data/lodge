"""Resolve per-object values in governed operation parameters."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from backend.modules.managed_pipelines.errors import ManagedPipelineValidationError

OBJECT_PROPERTY_BINDING = "$object_property"


def resolve_operation_parameter_bindings(
    value: Any,
    *,
    row: Mapping[str, Any],
) -> Any:
    """Resolve explicit object-property bindings against one ontology row."""

    if isinstance(value, Mapping):
        if OBJECT_PROPERTY_BINDING in value:
            _validate_binding(value)
            property_name = str(value[OBJECT_PROPERTY_BINDING]).strip()
            properties = row.get("properties")
            if not isinstance(properties, Mapping):
                raise ManagedPipelineValidationError(
                    f"operation parameter binding {property_name!r} requires "
                    "an ontology row with a properties object"
                )
            if property_name not in properties:
                raise ManagedPipelineValidationError(
                    f"operation parameter binding references missing object "
                    f"property {property_name!r}"
                )
            return properties[property_name]
        return {
            str(key): resolve_operation_parameter_bindings(item, row=row)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [resolve_operation_parameter_bindings(item, row=row) for item in value]
    if isinstance(value, tuple):
        return [resolve_operation_parameter_bindings(item, row=row) for item in value]
    return value


def _validate_binding(value: Mapping[str, Any]) -> None:
    if set(value) != {OBJECT_PROPERTY_BINDING}:
        raise ManagedPipelineValidationError(
            f"{OBJECT_PROPERTY_BINDING} must be the only key in its binding object"
        )
    property_name = value.get(OBJECT_PROPERTY_BINDING)
    if not isinstance(property_name, str) or not property_name.strip():
        raise ManagedPipelineValidationError(
            f"{OBJECT_PROPERTY_BINDING} must name a non-empty object property"
        )


__all__ = [
    "OBJECT_PROPERTY_BINDING",
    "resolve_operation_parameter_bindings",
]
