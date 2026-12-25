"""Deterministic ontology-native entity selection for resource-task roles."""

from __future__ import annotations

import re
import uuid
from typing import Any

from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import branch_scope_clause
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operations import OntologyOperationRun
from backend.modules.ontology.operations.errors import OperationValidationError
from backend.modules.ontology.operations.object_state import (
    current_state_for_entity,
    validate_entity_state,
)
from backend.modules.ontology.operations.protected_values import effect_properties
from backend.modules.ontology.operations.query_filters import tenant_filter
from backend.modules.ontology.operations.resource_task_reservations import (
    reservation_owns_state,
)

MAX_SELECTOR_ENTITY_TYPES = 32
MAX_SELECTOR_CAPABILITIES = 32
MAX_SELECTOR_COUNT = 32
MAX_SELECTOR_CANDIDATES = 512
_PROPERTY_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,127}$")
_SELECTOR_KEYS = frozenset(
    {"entity_types", "capability_property", "required_capabilities", "count"}
)


def validate_role_selector(role: dict[str, Any]) -> None:
    selector = role.get("selector")
    refs = role.get("entity_refs")
    if selector is None:
        _validate_refs(refs, role.get("name"))
        return
    if refs not in (None, []):
        raise OperationValidationError(
            f"resource_task role {role.get('name')!r} must use entity_refs or selector, not both"
        )
    if not isinstance(selector, dict):
        raise OperationValidationError("resource_task role selector must be an object")
    unknown = sorted(set(selector) - _SELECTOR_KEYS)
    if unknown:
        raise OperationValidationError(
            f"resource_task role selector has unsupported fields: {', '.join(unknown)}"
        )
    entity_types = selector.get("entity_types")
    if (
        not isinstance(entity_types, list)
        or not entity_types
        or len(entity_types) > MAX_SELECTOR_ENTITY_TYPES
        or any(not isinstance(value, str) or not value.strip() for value in entity_types)
        or len(set(entity_types)) != len(entity_types)
    ):
        raise OperationValidationError(
            "resource_task role selector entity_types must contain 1 to 32 unique names"
        )
    capability_property = selector.get("capability_property")
    if not isinstance(capability_property, str) or not _PROPERTY_NAME.fullmatch(
        capability_property
    ):
        raise OperationValidationError(
            "resource_task role selector requires a valid capability_property"
        )
    capabilities = selector.get("required_capabilities")
    if (
        not isinstance(capabilities, list)
        or not capabilities
        or len(capabilities) > MAX_SELECTOR_CAPABILITIES
        or any(not isinstance(value, str) or not value.strip() for value in capabilities)
        or len(set(capabilities)) != len(capabilities)
    ):
        raise OperationValidationError(
            "resource_task role selector required_capabilities must contain 1 to 32 unique values"
        )
    count = selector.get("count", 1)
    if (
        isinstance(count, bool)
        or not isinstance(count, int)
        or not 1 <= count <= MAX_SELECTOR_COUNT
    ):
        raise OperationValidationError(
            f"resource_task role selector count must be an integer from 1 to {MAX_SELECTOR_COUNT}"
        )


def select_role_entities(
    session: Session,
    *,
    run: OntologyOperationRun,
    role: dict[str, Any],
    frozen_entity_ids: tuple[uuid.UUID, ...] | None,
) -> tuple[tuple[Entity, ...], dict[str, Any]]:
    """Select or revalidate an exact frozen role assignment."""

    selector = role["selector"]
    required_states = tuple(str(value) for value in role.get("required_states", []))
    statement = select(Entity).where(
        Entity.project_id == run.project_id,
        col(Entity.archived_at).is_(None),
        col(Entity.entity_type).in_(selector["entity_types"]),
        branch_scope_clause(Entity),
    )
    statement = tenant_filter(statement, Entity, run.tenant_id)
    candidates = list(
        session.exec(
            statement.order_by(col(Entity.canonical_name), col(Entity.id)).limit(
                MAX_SELECTOR_CANDIDATES + 1
            )
        ).all()
    )
    if len(candidates) > MAX_SELECTOR_CANDIDATES:
        raise OperationValidationError(
            f"Role {role['name']!r} selector matched more than "
            f"{MAX_SELECTOR_CANDIDATES} candidates; narrow entity_types"
        )
    required = set(selector["required_capabilities"])
    capability_property = selector["capability_property"]
    eligible: list[Entity] = []
    rejected: list[dict[str, Any]] = []
    for entity in candidates:
        state = current_state_for_entity(session, entity)
        if state is None:
            rejected.append(
                {"entity_id": str(entity.id), "reasons": [{"kind": "state_unavailable"}]}
            )
            continue
        raw_capabilities = effect_properties(session, entity, [capability_property]).get(
            capability_property
        )
        capabilities = (
            {value for value in raw_capabilities if isinstance(value, str)}
            if isinstance(raw_capabilities, list)
            else set()
        )
        reasons = []
        missing = sorted(required - capabilities)
        if missing:
            reasons.append({"kind": "missing_capabilities", "values": missing})
        if required_states:
            for required_state in required_states:
                validate_entity_state(session, entity, required_state)
            if state not in required_states and not reservation_owns_state(
                session,
                run=run,
                role=role,
                entity=entity,
                state=state,
            ):
                reasons.append({"kind": "state", "actual": state})
        if reasons:
            rejected.append({"entity_id": str(entity.id), "reasons": reasons})
        else:
            eligible.append(entity)
    count = int(selector.get("count", 1))
    if frozen_entity_ids is None:
        selected = tuple(eligible[:count])
    else:
        eligible_by_id = {entity.id: entity for entity in eligible}
        if len(frozen_entity_ids) != count or any(
            entity_id not in eligible_by_id for entity_id in frozen_entity_ids
        ):
            raise OperationValidationError(
                f"Role {role['name']!r} frozen assignment is no longer eligible"
            )
        selected = tuple(eligible_by_id[entity_id] for entity_id in frozen_entity_ids)
    if len(selected) != count:
        raise OperationValidationError(
            f"Role {role['name']!r} requires {count} eligible entities but found {len(eligible)}"
        )
    audit = {
        "mode": "ontology_capability_selector",
        "capability_property": capability_property,
        "required_capabilities": sorted(required),
        "required_states": list(required_states),
        "candidate_entity_ids": [str(entity.id) for entity in candidates],
        "eligible_entity_ids": [str(entity.id) for entity in eligible],
        "selected_entity_ids": [str(entity.id) for entity in selected],
        "rejected": rejected,
        "ordering": "canonical_name_then_entity_id",
        "frozen": frozen_entity_ids is not None,
    }
    return selected, audit


def frozen_role_entity_ids(
    run: OntologyOperationRun, role_name: str
) -> tuple[uuid.UUID, ...] | None:
    result = dict(run.result or {})
    resource_task = dict(result.get("resource_task") or {})
    selections = resource_task.get("role_selections") or result.get("role_selections") or {}
    audit = dict(selections).get(role_name) if isinstance(selections, dict) else None
    if not isinstance(audit, dict):
        return None
    values = audit.get("selected_entity_ids")
    if not isinstance(values, list) or not values:
        raise OperationValidationError(f"Role {role_name!r} has an invalid frozen assignment")
    try:
        return tuple(uuid.UUID(str(value)) for value in values)
    except (TypeError, ValueError) as exc:
        raise OperationValidationError(
            f"Role {role_name!r} has an invalid frozen assignment"
        ) from exc


def _validate_refs(refs: Any, role_name: Any) -> None:
    if (
        not isinstance(refs, list)
        or not refs
        or any(not isinstance(ref, str) or not ref.strip() for ref in refs)
    ):
        raise OperationValidationError(
            f"resource_task role {role_name!r} requires entity_refs or selector"
        )


__all__ = ["frozen_role_entity_ids", "select_role_entities", "validate_role_selector"]
