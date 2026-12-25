"""Pure string/id parsing helpers for typed graph effect definitions."""

from __future__ import annotations

import uuid
from typing import Any

from backend.modules.ontology.operations.errors import OperationValidationError


def _optional_ref(value: Any) -> str | None:
    if value in (None, ""):
        return None
    ref = str(value)
    _validate_type_name(ref)
    return ref


def _required_type_name(value: Any, field_name: str) -> str:
    name = str(value or "")
    try:
        _validate_type_name(name)
    except OperationValidationError as exc:
        raise OperationValidationError(f"{field_name} must be a snake_case identifier") from exc
    return name


def _validate_type_name(value: str) -> None:
    if not value or len(value) > 64 or not value.replace("_", "").isalnum():
        raise OperationValidationError("type names must be non-empty snake_case identifiers")


def _uuid_from_value(value: Any, label: str) -> uuid.UUID:
    try:
        return uuid.UUID(str(value))
    except (TypeError, ValueError) as exc:
        raise OperationValidationError(f"{label} must resolve to a UUID") from exc
