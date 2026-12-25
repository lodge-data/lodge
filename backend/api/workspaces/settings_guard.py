"""Shared HTTP mapping for workspace ``settings_json`` validation.

Both the Operations and Ontology workspace routers accept the same thin
settings blob; this maps the typed validation errors onto HTTP statuses
in one place (413 for size, 422 for shape).
"""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException

from backend.modules.ontology.operations.workspace_settings import (
    SettingsJsonTooLargeError,
    validate_workspace_settings_json,
)


def require_valid_settings_json(value: dict[str, Any]) -> None:
    try:
        validate_workspace_settings_json(value)
    except SettingsJsonTooLargeError as exc:
        raise HTTPException(status_code=413, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


__all__ = ["require_valid_settings_json"]
