"""Typed view of a registered cohort shape's descriptor (the registry's stored record)."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any, cast

from pydantic import TypeAdapter

from backend.modules.ontology.timeseries.summary import HistorySummaryRequest
from backend.modules.ontology.timeseries.summary_subset_index import ShapeDescription

_UUID_ADAPTER = TypeAdapter(uuid.UUID)


def build_descriptor(
    *,
    shape_id: str,
    stable_prefix: str,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    branch_id: uuid.UUID | None,
    open_inputs: bool,
    property_names: list[str],
    request: HistorySummaryRequest,
    group_filters: dict[str, list[str]],
    shape_dimensions: dict[str, Any],
) -> dict[str, Any]:
    return {
        "_shape_id": shape_id,
        "_stable_prefix": stable_prefix,
        "tenant_id": str(tenant_id) if tenant_id is not None else None,
        "project_id": str(project_id),
        "branch_id": str(branch_id) if branch_id is not None else None,
        "open_inputs": open_inputs,
        "property_names": sorted(set(property_names)),
        "request": request.model_dump(mode="json"),
        "group_filters": {name: sorted(values) for name, values in sorted(group_filters.items())},
        "shape_dimensions": shape_dimensions,
    }


def required_uuid(value: Any) -> uuid.UUID:
    return _UUID_ADAPTER.validate_python(value)


def optional_uuid(value: Any) -> uuid.UUID | None:
    return None if value is None else required_uuid(value)


def parse_descriptor(descriptor: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(descriptor, dict):
        raise ValueError("summary projection descriptor must be an object")
    request = HistorySummaryRequest.model_validate(descriptor["request"])
    return {
        "tenant_id": optional_uuid(descriptor.get("tenant_id")),
        "project_id": required_uuid(descriptor["project_id"]),
        "branch_id": optional_uuid(descriptor.get("branch_id")),
        "open_inputs": descriptor.get("open_inputs") is True,
        "property_names": [str(value) for value in descriptor["property_names"]],
        "request": request,
        "group_filters": {
            str(name): [str(value) for value in values]
            for name, values in descriptor.get("group_filters", {}).items()
        },
        "shape_dimensions": cast(dict[str, Any], descriptor.get("shape_dimensions", {})),
    }


def shape_description(parsed: dict[str, Any]) -> ShapeDescription:
    return ShapeDescription(
        tenant_id=parsed["tenant_id"],
        project_id=parsed["project_id"],
        branch_id=parsed["branch_id"],
        property_names=frozenset(parsed["property_names"]),
        request=parsed["request"],
        group_filters=parsed["group_filters"],
        shape_dimensions=parsed["shape_dimensions"],
    )


def cache_context_for_descriptor(session: Any, parsed: dict[str, Any], resolver: Callable) -> Any:
    """Resolve a worker's cache context against the current input state."""
    return resolver(
        session,
        tenant_id=parsed["tenant_id"],
        project_id=parsed["project_id"],
        branch_id=parsed["branch_id"],
        property_names=frozenset(parsed["property_names"]),
        request=parsed["request"],
        shape_dimensions=parsed["shape_dimensions"],
        force_open_inputs=parsed["open_inputs"],
    )


__all__ = ["optional_uuid", "parse_descriptor", "required_uuid", "shape_description"]
