"""Validation and bounds for deterministic operation graph inputs."""

from __future__ import annotations

from typing import Any

from backend.modules.ontology.operations.errors import OperationValidationError
from backend.modules.ontology.projection.contract import (
    REVIEW_STATUS_ACCEPTED,
    REVIEW_STATUS_MANUAL_ASSERTED,
    REVIEW_STATUSES,
)

_MAX_HOPS = 8
_MAX_ENTITIES = 1_000
_MAX_RELATIONSHIPS = 4_000
_MAX_PROPERTY_PROJECTION_SELECTORS = 128
_MAX_PROPERTY_PROJECTION_FIELDS = 256
_DEFAULT_REVIEW_STATUSES = [REVIEW_STATUS_ACCEPTED, REVIEW_STATUS_MANUAL_ASSERTED]


def validate_graph_snapshot_config(raw: Any) -> None:
    if raw is None:
        return
    if not isinstance(raw, dict):
        raise OperationValidationError("function graph_snapshot must be an object")
    direction = raw.get("direction", "both")
    if direction not in {"both", "outgoing", "incoming"}:
        raise OperationValidationError(
            "function graph_snapshot.direction must be both, outgoing, or incoming"
        )
    _bounded_integer(raw, "max_hops", default=4, upper=_MAX_HOPS)
    _bounded_integer(raw, "max_entities", default=256, upper=_MAX_ENTITIES)
    _bounded_integer(raw, "max_relationships", default=1_024, upper=_MAX_RELATIONSHIPS)
    relationship_types = raw.get("relationship_types")
    if relationship_types is not None:
        if (
            not isinstance(relationship_types, list)
            or not relationship_types
            or len(relationship_types) > 128
            or any(
                not isinstance(value, str) or not value.strip() or len(value) > 64
                for value in relationship_types
            )
        ):
            raise OperationValidationError(
                "function graph_snapshot.relationship_types must contain 1 to 128 names"
            )
        if len(set(relationship_types)) != len(relationship_types):
            raise OperationValidationError(
                "function graph_snapshot.relationship_types must be unique"
            )
    _validate_property_fields(raw.get("entity_property_fields"), "entity_property_fields")
    _validate_property_fields(
        raw.get("entity_property_matches_root"), "entity_property_matches_root"
    )
    _validate_property_fields(raw.get("root_entity_property_fields"), "root_entity_property_fields")
    _validate_property_fields(raw.get("timeseries_property_fields"), "timeseries_property_fields")
    _validate_property_fields(
        raw.get("relationship_property_fields"),
        "relationship_property_fields",
    )
    review_statuses = raw.get("review_statuses", _DEFAULT_REVIEW_STATUSES)
    if (
        not isinstance(review_statuses, list)
        or not review_statuses
        or any(status not in REVIEW_STATUSES for status in review_statuses)
        or len(set(review_statuses)) != len(review_statuses)
    ):
        raise OperationValidationError(
            "function graph_snapshot.review_statuses must contain unique valid statuses"
        )


def _bounded_integer(raw: dict[str, Any], key: str, *, default: int, upper: int) -> int:
    value = raw.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= upper:
        raise OperationValidationError(
            f"function graph_snapshot.{key} must be an integer from 1 to {upper}"
        )
    return value


def _validate_property_fields(raw: Any, key: str) -> None:
    if raw is None:
        return
    if not isinstance(raw, dict) or len(raw) > _MAX_PROPERTY_PROJECTION_SELECTORS:
        raise OperationValidationError(
            f"function graph_snapshot.{key} must be an object with at most "
            f"{_MAX_PROPERTY_PROJECTION_SELECTORS} type selectors"
        )
    for selector, fields in raw.items():
        if (
            not isinstance(selector, str)
            or not selector.strip()
            or len(selector) > 64
            or not isinstance(fields, list)
            or len(fields) > _MAX_PROPERTY_PROJECTION_FIELDS
            or any(
                not isinstance(field, str) or not field.strip() or len(field) > 128
                for field in fields
            )
            or len(set(fields)) != len(fields)
        ):
            raise OperationValidationError(
                f"function graph_snapshot.{key} values must be unique property-name "
                f"lists with at most {_MAX_PROPERTY_PROJECTION_FIELDS} fields"
            )
