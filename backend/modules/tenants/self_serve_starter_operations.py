"""Resolve data-declared operation bindings for the self-serve reference build."""

from __future__ import annotations

from typing import Any

from sqlmodel import Session, col, select

from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project


class StarterOperationBindingError(ValueError):
    """A reference-build operation binding is incomplete or inconsistent."""


def resolve_operation_adapter_config(
    session: Session,
    *,
    project: Project,
    definition: dict[str, Any],
) -> dict[str, Any]:
    """Resolve map entities and persisted route evidence after materialization."""

    config = dict(definition.get("adapter_config") or {})
    binding = definition.get("map_binding")
    if binding is None:
        return config
    if not isinstance(binding, dict):
        raise StarterOperationBindingError("starter operation map_binding must be an object")

    anchor = _resolve_entity(
        session,
        project=project,
        reference=binding.get("anchor"),
        role="map anchor",
    )
    plan = _resolve_entity(
        session,
        project=project,
        reference=binding.get("plan"),
        role="plan entity",
    )
    target_entity_type = _text(definition, "target_entity_type")
    if plan.entity_type != target_entity_type:
        raise StarterOperationBindingError(
            f"starter operation {_text(definition, 'name')!r} plan entity type "
            f"{plan.entity_type!r} does not match its target"
        )
    config.update(
        {
            "map_anchor_entity_id": str(anchor.id),
            "plan_entity_id": str(plan.id),
        }
    )

    route_property = binding.get("course_of_action_property")
    if route_property is not None:
        if not isinstance(route_property, str) or not route_property.strip():
            raise StarterOperationBindingError(
                "starter operation course_of_action_property must be non-empty text"
            )
        config["course_of_action"] = _course_of_action(
            plan.properties.get(route_property),
            operation=definition,
        )
    return config


def _resolve_entity(
    session: Session,
    *,
    project: Project,
    reference: Any,
    role: str,
) -> Entity:
    if not isinstance(reference, dict):
        raise StarterOperationBindingError(f"starter operation {role} reference is required")
    entity_type = _text(reference, "entity_type")
    identity_property = _text(reference, "identity_property")
    identity_value = _text(reference, "identity_value")
    candidates = session.exec(
        select(Entity).where(
            Entity.project_id == project.id,
            Entity.tenant_id == project.tenant_id,
            Entity.entity_type == entity_type,
            col(Entity.archived_at).is_(None),
        )
    ).all()
    matches = [
        entity
        for entity in candidates
        if str(entity.properties.get(identity_property, "")) == identity_value
    ]
    if len(matches) != 1:
        raise StarterOperationBindingError(
            f"starter operation {role} must resolve exactly one {entity_type!r} entity "
            f"for {identity_property}={identity_value!r}; found {len(matches)}"
        )
    return matches[0]


def _course_of_action(value: Any, *, operation: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise StarterOperationBindingError(
            f"starter operation {_text(operation, 'name')!r} route property must be an object"
        )
    geometry = value.get("geometry")
    coordinates = geometry.get("coordinates") if isinstance(geometry, dict) else None
    if not isinstance(coordinates, list) or len(coordinates) < 2:
        raise StarterOperationBindingError(
            f"starter operation {_text(operation, 'name')!r} route requires coordinates"
        )
    resources = []
    resource = value.get("resource")
    if isinstance(resource, dict):
        resource_id = resource.get("id")
        resource_name = resource.get("name")
        if isinstance(resource_id, str) and isinstance(resource_name, str):
            resources.append(
                {
                    "id": resource_id,
                    "name": resource_name,
                    "entity_type": str(resource.get("entity_type") or "moving_resource"),
                    "available": True,
                }
            )
    duration_seconds = value.get("duration_seconds")
    return {
        "objective": _optional_text(operation, "description") or _text(operation, "display_name"),
        "duration_minutes": (
            float(duration_seconds) / 60 if isinstance(duration_seconds, (int, float)) else 0
        ),
        "dependencies": [],
        "resources": resources,
        "feasibility": "feasible",
        "expected_risk": "low",
        "confidence": 1,
        "assumptions": list(value.get("assumptions") or []),
        "route": coordinates,
        "stops": list(value.get("stops") or []),
        "initial_resource_state": dict(value.get("initial_resource_state") or {}),
        "route_kind": "alternative",
        "route_source": "osrm" if str(value.get("provider")).upper() == "OSRM" else "configured",
        "scheduled_start_at": value.get("scheduled_start_at"),
        "scheduled_end_at": value.get("scheduled_end_at"),
    }


def _text(value: dict[str, Any], key: str) -> str:
    result = value.get(key)
    if not isinstance(result, str) or not result.strip():
        raise StarterOperationBindingError(
            f"starter operation field {key!r} must be non-empty text"
        )
    return result.strip()


def _optional_text(value: dict[str, Any], key: str) -> str | None:
    result = value.get(key)
    return result.strip() if isinstance(result, str) and result.strip() else None


__all__ = ["StarterOperationBindingError", "resolve_operation_adapter_config"]
