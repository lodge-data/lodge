"""Action-owned entity property writeback and ownership precedence.

Three writers share an entity's properties and they do not have the same
owner. Source properties belong to tabular materialization, which rewrites
``Entity.properties`` and purges every key no mapping declares. Human
overrides belong to a person. Governed operations own what they decide.

Read precedence is human override > action writeback > source.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Sequence
from dataclasses import replace
from datetime import datetime
from typing import Any, Literal, Mapping

from sqlmodel import Session, col, select

from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_profiles import EntityProfile
from backend.modules.ontology.entity_profiles.action_changes import (
    checked_action_plan,
    not_current,
    record_action_dated_changes,
)
from backend.modules.ontology.entity_profiles.action_layers import (
    WrittenLayer,
    write_hidden_layers,
    write_layers,
)
from backend.modules.ontology.entity_profiles.hand_edits import (
    HAND_EDIT,
    NOT_CURRENT,
    ActionWrite,
    NotAppliedReason,
    PersonDecision,
)
from backend.modules.ontology.entity_profiles.service import (
    _bounded_property_name,
    _json_safe,
    get_entity_profile,
    require_profile_write,
    sync_entity_property_values,
)
from backend.modules.ontology.property_writes.action_writes import ActionPropertyPlan
from backend.modules.ontology.timeseries.native_shadow import shadowed_names


def apply_action_writeback(
    session: Session,
    entity: Entity,
    *,
    properties: Mapping[str, Any],
    authority: Literal["principal", "system"],
    actor_id: uuid.UUID | None,
    operation_run_id: uuid.UUID | None,
    projection_envelope: Any | None = None,
    effective_at: datetime | None = None,
    person_decisions: Mapping[str, PersonDecision] | None = None,
) -> ActionWrite:
    """Record properties written by a governed operation, in the action layer.

    ``authority`` says whose entitlement this write carries, and is required with
    no default for the same reason it is on the manual-edit front door: the value
    you get by forgetting to pass one must never be the permissive one.
    ``"principal"`` requires the canonical ``write`` operation for the
    transaction's principal (the person the run executes for) on the record and
    every written property; ``"system"`` is only for writes no human authorized.

    Without this the effect layer was a second, unguarded door onto the same
    properties the manual route protects: an editor proposes a run whose
    parameters carry the value, a peer approves it, and execution wrote it.
    ``swap_entity_properties`` writes BOTH sides through here, so a restricted
    source refuses the whole swap.

    Three writers share one entity's properties and they do not have the same
    owner. Source properties belong to tabular materialization, which rewrites
    ``Entity.properties`` and whose cleanup pass deletes every key no mapping
    declares -- so an operation-written ``review_status`` stored there is
    purged on the next run, silently, along with the decision it represented.
    Human overrides belong to a person and must outrank an automation: an
    operation that re-derives a field must not quietly undo a correction
    someone made by hand. They do not outrank a person's later decision:
    ``person_decisions`` names the properties a person decided and when, and
    such a value replaces an earlier hand edit, in the human layer as well as
    here, so neither overlay can bring the old one back. The ledger row keeps
    the edit it replaced. Leaving the argument out makes every value an
    automation's.

    The source is sent only what the record shows afterwards. A value the
    record did not take is returned, and reported to the enclosing run, as not
    applied.

    So an operation writes here. The merged value is still projected onto
    ``Entity.properties`` because every read path and the typed filter index
    go through it, but the durable record is this layer, and materialization
    now treats these keys as owned rather than stale.

    Per-field provenance is recorded alongside: which run wrote it, who
    triggered that run, and when. "Who last set this and why" is answerable
    per field rather than per entity. A new action write of a field supersedes
    the action layer's earlier provenance for it: the layer holds one value.

    Every value is checked against the entity type's declarations before
    anything is written, the same type check the API write path applies
    (``property_writes.action_writes``); a refusal raises
    ``OperationValidationError`` naming the property and value. A
    time-varying property is not written to the action layer at all: it is
    recorded as a dated change holding from ``effective_at`` (when the action
    executed; now when not given), keeping the value it replaces in the
    history, and the entity shows the history's latest value.
    """
    if authority != "system":
        require_profile_write(session, entity, properties)
    edited_at = effective_at or utcnow()
    plan = checked_action_plan(session, entity, properties, effective_at=edited_at)
    # A refused source write raises after the dated changes are recorded, so
    # the savepoint is what keeps Lodge unchanged by a refused action.
    with session.begin_nested():
        return _write(
            session,
            entity,
            plan=plan,
            authority=authority,
            actor_id=actor_id,
            operation_run_id=operation_run_id,
            projection_envelope=projection_envelope,
            edited_at=edited_at,
            decisions=person_decisions or {},
        )


def _write(
    session: Session,
    entity: Entity,
    *,
    plan: ActionPropertyPlan,
    authority: Literal["principal", "system"],
    actor_id: uuid.UUID | None,
    operation_run_id: uuid.UUID | None,
    projection_envelope: Any | None,
    edited_at: datetime,
    decisions: Mapping[str, PersonDecision],
) -> ActionWrite:
    # One action is one change event: dated and flat changes are announced
    # together, so a property_changed rule fires once per write.
    dated_changed = record_action_dated_changes(
        session,
        entity,
        changes=plan.dated,
        actor_id=actor_id,
        operation_run_id=operation_run_id,
        projection_envelope=projection_envelope,
    )
    dated = {name: change.value for name, change in plan.dated.items()}
    not_applied: dict[str, NotAppliedReason] = {
        name: NOT_CURRENT for name in not_current(session, entity, dated)
    }
    flat = {_bounded_property_name(name): _json_safe(value) for name, value in plan.flat.items()}
    written = WrittenLayer(profile=None, blocked=frozenset(), changed=[])
    if flat:
        write_layer = (
            write_hidden_layers
            if authority == "principal" and _is_withheld(session, entity)
            else write_layers
        )
        written = write_layer(
            session,
            entity,
            properties=flat,
            actor_id=actor_id,
            operation_run_id=operation_run_id,
            projection_envelope=projection_envelope,
            decisions=decisions,
        )
        not_applied.update({name: HAND_EDIT for name in written.blocked})
    elif plan.dated:
        written = replace(written, profile=get_entity_profile(session, entity.id))

    # Source-backed values are written back to the source cells they came
    # from, and only those the record now shows.
    from backend.modules.ontology.source_writeback.scope import (
        note_source_edit,
        report_not_applied,
    )

    values = {**dated, **flat}
    result = ActionWrite(profile=written.profile, not_applied=not_applied)
    note_source_edit(
        session,
        entity,
        result.applied(values),
        temporal={name: change.value_type for name, change in plan.dated.items()},
        actor_id=actor_id,
        operation_run_id=operation_run_id,
        background=authority == "system",
        edited_at=edited_at,
    )
    report_not_applied(entity, values, not_applied)
    _announce_property_change(
        session, entity=entity, changed=sorted({*written.changed, *dated_changed})
    )
    return result


def _is_withheld(session: Session, entity: Entity) -> bool:
    from backend.modules.assets.types import AssetKind
    from backend.modules.ontology.operations.protected_values import withheld_record_ids

    return bool(withheld_record_ids(session, AssetKind.ENTITY, [entity.id]))


def _announce_property_change(session: Session, *, entity: Entity, changed: list[str]) -> None:
    """Emit ``ontology.object.property_changed`` for an operational object.

    The verb and the matching rule trigger both existed already; nothing
    emitted it, so a ``property_changed`` rule could never fire. That is the
    gap that made an inbound reply undetectable: the reply lands, a property
    on the draft changes, and nothing woke up.

    Only for operational types. Every entity in the graph changes properties
    during ordinary materialization, and announcing all of them would be a
    firehose of events no rule is watching -- an object in a lifecycle is a
    small, deliberate subset.

    The payload names which properties changed rather than their values. A
    rule matches on the name, and this verb is webhook-visible, so the values
    stay behind project authorization.
    """
    if not changed:
        return
    from backend.models.projects.projects import get_project_tenant_id
    from backend.modules.events.bus import build_domain_event, publish_and_persist
    from backend.modules.ontology.operations.object_state import is_operational_entity_type

    if not is_operational_entity_type(session, entity):
        return
    # Resolve tenancy from the project rather than trusting the entity's own
    # column. This runs from a background sweep with no ambient tenant, and
    # legacy rows carry NULL, so the entity's value is exactly the case that
    # would otherwise emit an unattributed event.
    tenant_id = entity.tenant_id or get_project_tenant_id(session, entity.project_id)
    publish_and_persist(
        session,
        build_domain_event(
            verb="ontology.object.property_changed",
            asset_kind="entity",
            asset_id=entity.id,
            project_id=entity.project_id,
            tenant_id=tenant_id,
            payload={
                "entity_id": str(entity.id),
                "entity_type": entity.entity_type,
                "changed": changed,
            },
        ),
    )


def action_owned_properties_by_entity(
    session: Session, entity_ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, dict[str, Any]]:
    """Action-owned property values, keyed per entity.

    Per entity, not unioned. A union would let one entity's ``review_status``
    keep a stale ``review_status`` alive on a sibling that never had one --
    cross-contamination that reads as data appearing from nowhere.
    """
    rows = session.exec(
        select(EntityProfile.entity_id, EntityProfile.action_writeback).where(
            col(EntityProfile.entity_id).in_(list(entity_ids))
        )
    ).all()
    return {
        entity_id: dict((writeback or {}).get("properties") or {}) for entity_id, writeback in rows
    }


def reapply_ownership_overlay(session: Session, entities: Sequence[Entity]) -> None:
    """Re-assert ownership precedence after a source write.

    Excluding action-owned keys from the cleanup purge is not sufficient.
    Materialization merges source properties *over* ``Entity.properties``, so
    a key that a mapping also declares is overwritten with the source value
    and the operation's decision is gone -- silently, and only for exactly the
    fields both writers care about, which are the interesting ones.

    So after source writes land, the overlay is re-applied in precedence
    order: source, then this entity's action writeback, then the human
    override. Last writer wins, and the last writer is the one with the
    strongest claim. A property shown from its own dated history is left
    alone: a value either layer still holds for it is older than the history.

    Twin implementation: tabular materialization's set-based cleanup
    (tabular_mapping/materialization/property_purge.py,
    ``purge_stale_entity_properties``) applies this same precedence as a
    jsonb ``||`` chain in SQL. A change to the precedence rule here must be
    mirrored there; the SQL side is pinned by
    test_tabular_materialization_property_purge.py.
    """
    if not entities:
        return
    by_id = {entity.id: entity for entity in entities}
    rows = session.exec(
        select(
            EntityProfile.entity_id,
            EntityProfile.action_writeback,
            EntityProfile.user_overrides,
        ).where(col(EntityProfile.entity_id).in_(list(by_id)))
    ).all()
    touched: list[Entity] = []
    for entity_id, writeback, overrides in rows:
        entity = by_id.get(entity_id)
        if entity is None:
            continue
        layers = {
            **((writeback or {}).get("properties") or {}),
            **((overrides or {}).get("properties") or {}),
        }
        history = shadowed_names(entity)
        effective = {
            **(entity.properties or {}),
            **{name: value for name, value in layers.items() if name not in history},
        }
        if effective != (entity.properties or {}):
            entity.properties = effective
            session.add(entity)
            touched.append(entity)
    if touched:
        session.flush()
        for entity in touched:
            sync_entity_property_values(session, entity)
