"""The property write rules, applied to what a governed action writes.

An action (an operation run's effect, or an adapter writing back on a run's
behalf) is checked against the entity type's declarations exactly as an API
write is: every value goes through :meth:`WriteSchema.coerce`, so a value the
declared type cannot hold (``"Yes"`` for a boolean) is refused before
anything is written.

What differs is how a time-varying property is written. An API caller that
sends a flat value for one is refused and told to send it dated, because only
the caller knows when the fact began. An action knows: its execution is the
event that makes the value hold. So a value an action writes to a
time-varying property is recorded as a dated change through
:func:`changes.record_property_change`, the mechanism
``record_entity_property_change`` uses, keeping the value it replaces in the
history. It holds from the instant the action executed, or from the
``valid_from`` the effect binds explicitly (``{"value": ..., "valid_from":
...}``).

``valid_from`` and ``observed_at`` may name the same instant here, and that
is accepted for a reason that does not apply to research. ``refuse_research_time``
refuses a dated value whose start is the moment its source was read, because
that dates the research, not the fact. An action does not read a source about
the world; it is the source of the fact, and the moment it executed is both
when the fact began and when Lodge recorded it. Research-sourced writes do not
pass through this module and keep that refusal.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlmodel import Session

from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.modules.ontology.property_writes.changes import record_property_change
from backend.modules.ontology.property_writes.schema import WriteSchema, write_schemas_by_type
from backend.modules.ontology.property_writes.values import PropertyWriteError
from backend.modules.ontology.property_writes.write_plan import (
    parse_instant,
    refresh_after_dated_writes,
    replaced_value,
    same_value,
)
from backend.modules.ontology.timeseries.native_shadow import shadowed_names
from backend.modules.ontology.timeseries.observations import normalize_observation_value

#: An effect property binding that says when its value began to hold.
_DATED_BINDING_KEYS = frozenset({"value", "valid_from"})


def is_dated_binding(value: Any) -> bool:
    """Whether ``value`` is ``{"value": ..., "valid_from": ...}`` and nothing else."""

    return isinstance(value, Mapping) and set(value) == _DATED_BINDING_KEYS


def map_dated_binding(binding: Mapping[str, Any], render: Callable[[Any], Any]) -> dict[str, Any]:
    """``binding`` with ``render`` applied to both its value and its ``valid_from``."""

    return {"value": render(binding["value"]), "valid_from": render(binding["valid_from"])}


@dataclass(frozen=True)
class ActionChange:
    """One time-varying property an action sets: its value and when it began."""

    value: Any
    valid_from: datetime
    value_type: str


@dataclass(frozen=True)
class ActionPropertyPlan:
    """An action's properties, checked and split by where they are stored."""

    flat: dict[str, Any] = field(default_factory=dict)
    dated: dict[str, ActionChange] = field(default_factory=dict)
    #: Time-varying names the action sets to null (kept in ``flat``).
    history_clears: set[str] = field(default_factory=set)

    def refuse_history_clears(self, shadowed: frozenset[str]) -> None:
        """Refuse a null for a name whose value is the latest point of its history."""

        blocked = sorted(self.history_clears & shadowed)
        if blocked:
            raise PropertyWriteError(_history_clear_refusal(blocked[0]))


def plan_action_properties(
    session: Session,
    *,
    entity: Entity,
    properties: Mapping[str, Any],
    effective_at: datetime,
) -> ActionPropertyPlan:
    """Check ``properties`` against ``entity``'s type; nothing is written.

    ``effective_at`` is when the action executed, the default start of every
    change it records. Raises :class:`PropertyWriteError` naming the property
    and value for anything the type cannot store as given.
    """

    if not properties:
        return ActionPropertyPlan()
    schema = action_write_schema(
        session,
        project_id=entity.project_id,
        tenant_id=entity.tenant_id,
        entity_type=entity.entity_type,
        names=properties,
    )
    return plan_with_schema(
        schema,
        properties,
        effective_at=effective_at,
        shadowed=shadowed_names(entity),
    )


def action_write_schema(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    entity_type: str,
    names: Mapping[str, Any],
) -> WriteSchema | None:
    """``entity_type``'s write schema for the property names an action writes."""

    return write_schemas_by_type(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
        entity_types=[entity_type],
        property_names=[str(name).strip() for name in names],
    ).get(entity_type)


def plan_with_schema(
    schema: WriteSchema | None,
    properties: Mapping[str, Any],
    *,
    effective_at: datetime,
    shadowed: frozenset[str] = frozenset(),
) -> ActionPropertyPlan:
    """:func:`plan_action_properties` against an already loaded schema.

    ``shadowed`` names the properties whose current value is the latest point
    of the entity's own history (empty for an entity not yet created).
    """

    plan = ActionPropertyPlan()
    for raw_key, raw_value in properties.items():
        name = str(raw_key).strip()
        value_type = schema.time_varying(name) if schema is not None else None
        value, explicit_from = raw_value, None
        if is_dated_binding(raw_value):
            if value_type is None:
                raise PropertyWriteError(not_time_varying_refusal(name, schema))
            value, explicit_from = raw_value["value"], raw_value["valid_from"]
        if schema is not None:
            value = schema.coerce(name, value)
        if value_type is None:
            plan.flat[raw_key] = value
            continue
        if value is None:
            # Clears a flat value stored before the property became
            # time-varying; a value the history holds is never blanked.
            plan.flat[raw_key] = None
            plan.history_clears.add(name)
            continue
        try:
            value = normalize_observation_value(value, value_type)
        except ValueError as exc:
            raise PropertyWriteError(f"Property {name!r}: {exc}.") from exc
        plan.dated[name] = ActionChange(
            value=value,
            valid_from=parse_instant(explicit_from, edge="from", label=f"{name}.valid_from")
            or effective_at,
            value_type=value_type,
        )
    plan.refuse_history_clears(shadowed)
    return plan


def record_action_changes(
    session: Session,
    *,
    entity: Entity,
    changes: Mapping[str, ActionChange],
    current: Mapping[str, Any],
    actor_id: uuid.UUID | None,
    operation_run_id: uuid.UUID | None,
) -> list[str]:
    """Record ``changes`` on ``entity`` as dated history; the names whose value moved.

    ``current`` is the entity's rendered property bag before the action. A
    value equal to the one the entity already shows is not a change and writes
    nothing. The value being replaced is kept, unless it is already the latest
    point of the entity's own history. Each observation carries the run in its
    ``source_locator`` and evidence, so lineage and undo find it by run id.
    The caller has authorized the write and forked ``entity`` into its branch.
    """

    if not changes:
        return []
    shadowed = shadowed_names(entity)
    observed_at = utcnow()
    run_text = str(operation_run_id) if operation_run_id is not None else None
    evidence = f"Set by action run {run_text}." if run_text else "Set by a governed action."
    locator: dict[str, Any] = {"kind": "ontology_operation", "operation_run_id": run_text}
    changed: list[str] = []
    for name, change in changes.items():
        if same_value(current.get(name), change.value):
            continue
        # A shadowed value is already the latest point of the history.
        replaced = None if name in shadowed else replaced_value(current, name, change.value)
        try:
            record_property_change(
                session,
                entity=entity,
                name=name,
                value=change.value,
                value_type=change.value_type,
                changed_on=change.valid_from,
                observed_at=observed_at,
                evidence=evidence,
                actor_id=actor_id,
                previous=replaced,
                source_locator=locator,
            )
        except ValueError as exc:
            raise PropertyWriteError(
                f"Property {name!r} on this {entity.entity_type!r} cannot record "
                f"{json.dumps(change.value, default=str)} (or keep the value it replaces, "
                f"{json.dumps(replaced, default=str)}) in its {change.value_type} history: {exc}."
            ) from exc
        changed.append(name)
    if changed:
        refresh_after_dated_writes(session, [entity], property_names=changed)
    return changed


def not_time_varying_refusal(name: str, schema: WriteSchema | None) -> str:
    """Why a dated binding cannot be honored for a property that holds one value."""

    entity_type = schema.entity_type if schema is not None else "this entity type"
    return (
        f"Property {name!r} on {entity_type!r} is not time-varying, so the valid_from this "
        "action binds for it cannot be honored: the property holds one value, not a history. "
        f"Bind {name!r} to a plain value, or declare it with 'temporal': true on the type."
    )


def _history_clear_refusal(name: str) -> str:
    return (
        f"Property {name!r} shows the latest value of its dated history, and this action sets "
        "it to null, which would blank a value the history still holds. Leave it out of the "
        "action, or record when it stopped holding as a dated value."
    )


__all__ = [
    "ActionChange",
    "ActionPropertyPlan",
    "action_write_schema",
    "is_dated_binding",
    "map_dated_binding",
    "not_time_varying_refusal",
    "plan_action_properties",
    "plan_with_schema",
    "record_action_changes",
]
