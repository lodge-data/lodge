"""Generated function settings validation."""

from __future__ import annotations

from typing import Any

import jsonschema

from backend.models.automation import Function
from backend.modules.managed_pipelines.errors import ManagedPipelineValidationError


def validate_function_settings(
    function: Function,
    settings: Any,
) -> dict[str, Any]:
    if settings is None:
        settings = {}
    if not isinstance(settings, dict):
        raise ManagedPipelineValidationError("function settings must be an object")
    schema = function.settings_schema or {}
    if not schema:
        return settings
    if not isinstance(schema, dict):
        raise ManagedPipelineValidationError("function settings schema must be an object")
    try:
        jsonschema.validate(settings, schema)
    except jsonschema.SchemaError as exc:
        raise ManagedPipelineValidationError(
            f"function settings schema is invalid: {exc.message}"
        ) from exc
    except jsonschema.ValidationError as exc:
        path = ".".join(str(part) for part in exc.absolute_path)
        field = f" at {path}" if path else ""
        raise ManagedPipelineValidationError(
            f"function settings{field}: {exc.message}"
        ) from exc
    return settings
