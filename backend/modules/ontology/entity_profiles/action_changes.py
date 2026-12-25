"""The checks and records behind one governed action's property write.

Every action write of entity properties goes through these steps:
``ownership.apply_action_writeback`` for an existing entity, and the
``create_entity`` and ``upsert_related_entities`` effects for an entity they
create or merge. This module holds what they share besides layering: the type
check against the entity type's declarations, the dated changes recorded for
time-varying properties, and the per-field provenance, where a new action
write of a field supersedes the action layer's earlier record of it.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Iterator, Mapping
from contextlib import contextmanager
from datetime import datetime
from typing import Any

from sqlalchemy import update
from sqlmodel import Session, col

from backend.core.ontology.branch_visibility import owned_by_dml_clause, owner_of
from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_property_provenance import OntologyPropertyProvenance
from backend.modules.assets import AssetKind
from backend.modules.ontology.property_writes.action_writes import (
    ActionChange,
    ActionPropertyPlan,
    action_write_schema,
    plan_action_properties,
    plan_with_schema,
    record_action_changes,
)
from backend.modules.ontology.property_writes.values import PropertyWriteError
from backend.modules.ontology.property_writes.write_plan import same_value
from backend.modules.ontology.timeseries.native_shadow import shadowed_names

#: ``emitter.ownership_layer`` of every provenance row an action write records.
ACTION_LAYER = "action"
#: The same field on the rows a person's hand edit records.
USER_LAYER = "user"


@contextmanager
def _as_operation_error() -> Iterator[None]:
    """Raise a write refusal as an ``OperationValidationError``.

    So the run that carried the value fails with the property and value named
    (409), and its savepoint keeps nothing it wrote.
    """

    from backend.modules.ontology.operations.errors import OperationValidationError

    try:
        yield
    except PropertyWriteError as exc:
        raise OperationValidationError(str(exc)) from exc


def checked_action_plan(
    session: Session,
    entity: Entity,
    properties: Mapping[str, Any],
    *,
    effective_at: datetime,
) -> ActionPropertyPlan:
    """``properties`` checked against ``entity``'s type, before any write."""

    with _as_operation_error():
        return plan_action_properties(
            session, entity=entity, properties=properties, effective_at=effective_at
        )


def checked_new_entity_plan(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    entity_type: str,
    properties: Mapping[str, Any],
    effective_at: datetime,
) -> ActionPropertyPlan:
    """:func:`checked_action_plan` for an entity an action is about to create."""

    return checked_plans_for_type(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
        entity_type=entity_type,
        items=[properties],
        effective_at=effective_at,
    )[0]


def checked_plans_for_type(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    entity_type: str,
    items: list[Mapping[str, Any]],
    effective_at: datetime,
) -> list[ActionPropertyPlan]:
    """One plan per property map in ``items``, all of ``entity_type``, one schema read.

    Each is planned as for a new entity; one that updates an existing entity
    is then checked with :func:`refuse_history_clears`.
    """

    names: dict[str, None] = {str(name): None for item in items for name in item}
    schema = action_write_schema(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
        entity_type=entity_type,
        names=names,
    )
    with _as_operation_error():
        return [plan_with_schema(schema, item, effective_at=effective_at) for item in items]


def refuse_history_clears(plan: ActionPropertyPlan, entity: Entity) -> None:
    """Refuse ``plan``'s nulls for names whose value on ``entity`` is its history's latest."""

    with _as_operation_error():
        plan.refuse_history_clears(shadowed_names(entity))


def rendered_properties(session: Session, entity: Entity) -> dict[str, Any]:
    from backend.modules.ontology.record_rendering import render_entity

    current = render_entity(session, entity)
    if current is None:
        from backend.modules.permissions.data_access.operation_gate import OperationRefused

        raise OperationRefused("The selected content is not available")
    return dict(current.get("properties") or {})


def not_current(session: Session, entity: Entity, dated: Mapping[str, Any]) -> list[str]:
    """The dated values just recorded that ``entity`` does not show.

    A change that began before the history's latest one, or that begins later,
    joins the history without becoming the record's value.
    """
    shadowed = shadowed_names(entity) & set(dated)
    if not shadowed:
        return []
    shown = rendered_properties(session, entity)
    return [
        name
        for name in dated
        if name in shadowed and name in shown and not same_value(shown[name], dated[name])
    ]


def record_action_dated_changes(
    session: Session,
    entity: Entity,
    *,
    changes: Mapping[str, ActionChange],
    actor_id: uuid.UUID | None,
    operation_run_id: uuid.UUID | None,
    projection_envelope: Any | None,
) -> list[str]:
    """Record an action's time-varying values as dated history; the names that moved."""

    if not changes:
        return []
    current = rendered_properties(session, entity)
    with _as_operation_error():
        changed = record_action_changes(
            session,
            entity=entity,
            changes=changes,
            current=current,
            actor_id=actor_id,
            operation_run_id=operation_run_id,
        )
    if changed and operation_run_id is not None and projection_envelope is not None:
        record_action_property_provenance(
            session,
            entity=entity,
            properties={name: changes[name].value for name in changed},
            operation_run_id=operation_run_id,
            projection_envelope=projection_envelope,
            actor_id=actor_id,
            suppressed=set(),
            valid_from={name: changes[name].valid_from for name in changed},
        )
    return changed


def record_action_property_provenance(
    session: Session,
    *,
    entity: Entity,
    properties: Mapping[str, Any],
    operation_run_id: uuid.UUID,
    projection_envelope: Any,
    actor_id: uuid.UUID | None,
    suppressed: set[str],
    valid_from: Mapping[str, datetime] | None = None,
) -> None:
    """Write the repo's standard per-field provenance for an action write.

    JSONB metadata on the profile answers "what did this operation write";
    only a row here puts the answer in the provenance queries every other
    writer's fields already appear in, so "who last set this and why" reads
    the same regardless of which of the three writers set it.

    The action layer holds one value per field, so the rows earlier action
    writes recorded for these fields are superseded first: they no longer
    assert anything, and a profile must not read the layer's own successive
    decisions as two sources disagreeing. ``valid_from`` names the fields
    recorded as dated history and when each value began to hold.
    """
    from backend.core.ontology.provenance.properties import (
        record_entity_property_provenance,
    )

    supersede_property_provenance(session, entity=entity, names=properties, layer=ACTION_LAYER)
    dated = valid_from or {}
    remaining = len(properties)
    for name, value in properties.items():
        remaining -= 1
        emitter: dict[str, Any] = {
            "kind": "ontology_operation_run",
            "id": str(operation_run_id),
            # Which layer wrote it, who triggered it, and whether it is
            # currently the effective value. Without these a consumer
            # reads an ordinary accepted row and presents a suppressed
            # action write as the value in force, when a human override
            # is actually winning.
            "ownership_layer": ACTION_LAYER,
            "actor_id": str(actor_id) if actor_id else None,
            "suppressed_by_user_override": name in suppressed,
        }
        if name in dated:
            emitter["valid_from"] = dated[name].isoformat()
        record_entity_property_provenance(
            session,
            project_id=entity.project_id,
            entity_id=entity.id,
            property_name=name,
            value=value,
            source_kind=AssetKind.ONTOLOGY_OPERATION,
            source_id=operation_run_id,
            tenant_id=entity.tenant_id,
            emitter=emitter,
            projection_envelope=projection_envelope,
            # Flush the full audit set and invalidate this one profile once.
            invalidate_profile=remaining == 0,
        )


def supersede_property_provenance(
    session: Session, *, entity: Entity, names: Iterable[str], layer: str
) -> None:
    """Mark ``layer``'s active provenance for ``names`` on ``entity`` stale.

    Scoped to the entity's own branch: a branch write never edits the record
    Main keeps for the Main entity it forked.
    """

    from backend.core.ontology.provenance.properties import (
        STATUS_ACTIVE,
        STATUS_STALE,
        TARGET_ENTITY_PROPERTY,
    )

    wanted = sorted({str(name) for name in names})
    if not wanted:
        return
    # Rows an earlier effect of this same run added are still pending.
    session.flush()
    session.execute(
        update(OntologyPropertyProvenance)
        .where(
            col(OntologyPropertyProvenance.entity_id) == entity.id,
            col(OntologyPropertyProvenance.target_kind) == TARGET_ENTITY_PROPERTY,
            col(OntologyPropertyProvenance.property_name).in_(wanted),
            col(OntologyPropertyProvenance.status) == STATUS_ACTIVE,
            OntologyPropertyProvenance.emitter["ownership_layer"].astext == layer,  # type: ignore[index]
            owned_by_dml_clause(OntologyPropertyProvenance, owner_of(entity, session), session),
        )
        .values(status=STATUS_STALE, updated_at=utcnow())
        .execution_options(synchronize_session=False)
    )


__all__ = [
    "ACTION_LAYER",
    "USER_LAYER",
    "checked_action_plan",
    "checked_new_entity_plan",
    "checked_plans_for_type",
    "not_current",
    "record_action_dated_changes",
    "record_action_property_provenance",
    "refuse_history_clears",
    "rendered_properties",
    "supersede_property_provenance",
]
