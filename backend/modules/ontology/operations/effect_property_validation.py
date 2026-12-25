"""Definition-time checks of the entity properties an operation's effects write.

An effect is checked when its operation type is defined, so a binding the
target type can never honor is refused then, not on the first run that
executes it. Two kinds can be known from the definition alone:

- a literal value the property's declared type cannot hold (``"Yes"`` for a
  boolean): every run would be refused by the write path's type check;
- a dated binding (``{"value": ..., "valid_from": ...}``) for a property that
  is not time-varying: a property holding one value has no history to date,
  and a literal ``valid_from`` that is not a date.

A value bound to a parameter, a target property, or a run fact is only known
when a run executes, and is checked then by the same write path.
"""

from __future__ import annotations

from typing import Any

from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.modules.ontology.operations.effect_shapes import RUN_SELECTOR_KEYS
from backend.modules.ontology.operations.errors import OperationValidationError
from backend.modules.ontology.property_writes.action_writes import (
    action_write_schema,
    is_dated_binding,
    not_time_varying_refusal,
)
from backend.modules.ontology.property_writes.values import PropertyWriteError
from backend.modules.ontology.property_writes.write_plan import parse_instant

#: Keys that make an effect value a binding resolved per run (or per related
#: item), not a literal.
_BOUND_KEYS = RUN_SELECTOR_KEYS | {"item_field"}
_BOUND = object()


def effect_property_target_type(
    effect: dict[str, Any], *, target_entity_type: str, created_types: dict[str, str]
) -> str | None:
    """The entity type whose properties ``effect`` writes, when the definition names it."""

    kind = effect.get("kind")
    if kind == "update_target_properties":
        return target_entity_type or None
    if kind in {"create_entity", "upsert_related_entities"}:
        return str(effect.get("entity_type") or "") or None
    if kind in {"update_entity", "update_entity_state"}:
        ref = str(effect.get("entity_ref") or "target")
        if ref == "target":
            return target_entity_type or None
        if ref.startswith("created:"):
            return created_types.get(ref.split(":", 1)[1])
    return None


def validate_effect_properties(
    session: Session,
    *,
    project: Project,
    entity_type: str,
    properties: Any,
    prefix: str,
) -> None:
    """Refuse the property bindings in ``properties`` that ``entity_type`` cannot honor."""

    if not isinstance(properties, dict) or not properties:
        return
    schema = action_write_schema(
        session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type=entity_type,
        names=properties,
    )
    for raw_name, binding in properties.items():
        name = str(raw_name).strip()
        label = f"{prefix}.properties.{name}"
        value = binding
        try:
            if is_dated_binding(binding):
                if schema is None or schema.time_varying(name) is None:
                    raise PropertyWriteError(not_time_varying_refusal(name, schema))
                valid_from = _literal(binding["valid_from"])
                if valid_from is not _BOUND:
                    parse_instant(valid_from, edge="from", label=f"{label}.valid_from")
                value = binding["value"]
            literal = _literal(value)
            if literal is not _BOUND and schema is not None:
                schema.coerce(name, literal)
        except PropertyWriteError as exc:
            raise OperationValidationError(f"{label}: {exc}") from exc


def _literal(value: Any) -> Any:
    """The literal an effect value always renders to, or ``_BOUND`` when a run decides it."""

    if not isinstance(value, dict):
        return value
    if "value" in value:
        return value["value"]
    if _BOUND_KEYS & set(value):
        return _BOUND
    return value


__all__ = ["effect_property_target_type", "validate_effect_properties"]
