"""Collection-backed related-entity writes for governed operation effects."""

from __future__ import annotations

import hashlib
from typing import Any

from sqlalchemy import func
from sqlmodel import Session, select

from backend.core.ontology.branch_scope import current_project_branch_id
from backend.core.ontology.registry.core import (
    create_entity as registry_create_entity,
)
from backend.models.knowledge.ontology_operations import (
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)
from backend.modules.ontology.entity_profiles.action_changes import (
    checked_plans_for_type,
    record_action_dated_changes,
)
from backend.modules.ontology.operations.effect_shapes import (
    ItemLink,
    related_entity_direction,
    related_item_links,
)
from backend.modules.ontology.operations.effects_context import _EffectContext
from backend.modules.ontology.operations.effects_item_links import (
    resolve_item_links,
    validate_item_link_values,
    write_item_links,
)
from backend.modules.ontology.operations.effects_lineage import (
    _record_operation_entity_lineage,
    _record_operation_relationship_lineage,
)
from backend.modules.ontology.operations.effects_refs import _render_value
from backend.modules.ontology.operations.effects_related_lookup import (
    _normalized_identity,
    _render_item_map,
    _upsert_relationship,
    entities_by_identities,
    require_identity_property_readable,
)
from backend.modules.ontology.operations.effects_related_reuse import (
    ReusedRecords,
    update_reused_entity,
)
from backend.modules.ontology.operations.effects_state import record_operation_state_transition
from backend.modules.ontology.operations.effects_type_lookup import (
    _validate_relationship_endpoints,
)
from backend.modules.ontology.operations.errors import OperationValidationError
from backend.modules.ontology.operations.object_state import (
    active_entity_type_named,
    ensure_object_state,
    is_operational_entity_type,
    require_starting_state,
    state_names,
)
from backend.modules.ontology.operations.person_decision import person_decisions
from backend.modules.ontology.projection.contract import ProjectionEnvelope


def execute_upsert_related_entities(
    session: Session,
    *,
    operation_type: OntologyOperationTypeDefinition,
    run: OntologyOperationRun,
    context: _EffectContext,
    effect: dict[str, Any],
    envelope: ProjectionEnvelope | None,
    effect_index: int,
) -> dict[str, Any]:
    """Resolve/create a parameter collection as entities linked to the target.

    The complete collection is validated before the first write. This makes a
    malformed contact fail the operation atomically instead of leaving a
    half-materialized parish profile behind.

    Item bindings render from the item (``item_field``), a literal (``value``),
    or the run's own facts (``run``, ``now``), so a note created per item can
    carry who wrote it and when.
    """

    target = context.target
    effective_at = context.applied_at

    def bind_run(value: dict[str, Any]) -> Any:
        return _render_value(value, run, context)

    parameter = str(effect.get("parameter") or "").strip()
    links = related_item_links(effect)
    items = _validated_items(dict(run.parameters or {}).get(parameter), effect, links)
    entity_type = str(effect["entity_type"])
    requested_states = _requested_states(session, run, entity_type, effect, items)
    identity_field = str(effect["identity_field"])
    identity_property = str(effect.get("identity_property") or identity_field)
    name_field = str(effect["canonical_name_field"])
    relationship_type = str(effect["relationship_type"])
    direction = related_entity_direction(effect)
    identities = [_normalized_identity(item[identity_field]) for item in items]
    _lock_identity_keys(
        session,
        run=run,
        entity_type=entity_type,
        identity_property=identity_property,
        identities=identities,
    )
    require_identity_property_readable(
        session, run=run, entity_type=entity_type, identity_property=identity_property
    )
    linked_per_item = resolve_item_links(
        session,
        operation_type=operation_type,
        run=run,
        related_entity_type=entity_type,
        links=links,
        items=items,
        parameter=parameter,
    )

    actor_id = run.executed_by or run.approved_by or run.proposed_by
    # Every item's properties are type-checked before the first write, like
    # the rest of the collection. The identity is excluded: it is the
    # normalized key every later run finds this entity by, and stays as such.
    rendered_items = [_render_item_map(effect.get("properties"), item, bind_run) for item in items]
    plans = checked_plans_for_type(
        session,
        project_id=run.project_id,
        tenant_id=run.tenant_id,
        entity_type=entity_type,
        items=[
            {key: value for key, value in rendered.items() if key != identity_property}
            for rendered in rendered_items
        ],
        effective_at=effective_at,
    )

    existing = entities_by_identities(
        session,
        run=run,
        entity_type=entity_type,
        identity_property=identity_property,
        identities=identities,
        readable_checked=True,
    )
    reused_records = ReusedRecords.load(session, list(existing.values()))
    resolved: list[dict[str, Any]] = []
    for item, identity, requested_state, linked_entities, plan, rendered in zip(
        items, identities, requested_states, linked_per_item, plans, rendered_items, strict=True
    ):
        canonical_name = str(item[name_field]).strip()
        not_applied: list[str] = []
        related = existing.get(identity)
        reused = related is not None
        if related is None:
            related = registry_create_entity(
                session,
                project_id=run.project_id,
                entity_type=entity_type,
                name=canonical_name,
                properties={**plan.flat, identity_property: identity},
                context="Materialized by a governed ontology operation.",
                projection_envelope=envelope,
                actor_id=actor_id,
            )
            record_action_dated_changes(
                session,
                related,
                changes=plan.dated,
                actor_id=actor_id,
                operation_run_id=run.id,
                projection_envelope=envelope,
            )
        else:
            related, not_applied = update_reused_entity(
                session,
                run=run,
                entity=related,
                records=reused_records,
                name=canonical_name,
                plan=plan,
                identity={identity_property: identity},
                # Every item came from the one parameter the run carried.
                decisions=person_decisions(
                    run, dict.fromkeys([*plan.flat, *plan.dated], {"parameter": parameter})
                ),
                envelope=envelope,
                effective_at=effective_at,
            )

        if is_operational_entity_type(session, related):
            object_state = ensure_object_state(
                session,
                related,
                actor_kind="operation",
                actor_id=run.executed_by or run.approved_by or run.proposed_by,
                operation_run_id=run.id,
            )
            if requested_state is not None:
                record_operation_state_transition(
                    session,
                    run=run,
                    entity=related,
                    object_state=object_state,
                    to_state=requested_state,
                    is_target=False,
                )

        from_entity, to_entity = (
            (related, target) if direction == "related_to_target" else (target, related)
        )
        _validate_relationship_endpoints(
            session,
            operation_type=operation_type,
            relationship_type=relationship_type,
            from_entity=from_entity,
            to_entity=to_entity,
        )
        relationship_properties = _render_item_map(
            effect.get("relationship_properties"), item, bind_run
        )
        relationship = _upsert_relationship(
            session,
            run=run,
            from_entity=from_entity,
            to_entity=to_entity,
            relationship_type=relationship_type,
            properties=relationship_properties,
            envelope=envelope,
        )

        _record_operation_entity_lineage(
            session,
            run=run,
            entity=related,
            effect_index=effect_index,
        )
        _record_operation_relationship_lineage(
            session,
            run=run,
            relationship=relationship,
            effect_index=effect_index,
        )
        item_links = write_item_links(
            session,
            run=run,
            bind_run=bind_run,
            related=related,
            item=item,
            links=links,
            linked_entities=linked_entities,
            envelope=envelope,
            effect_index=effect_index,
        )

        resolved.append(
            {
                "entity_id": str(related.id),
                "entity_type": related.entity_type,
                "canonical_name": related.canonical_name,
                "identity": identity,
                "reused": reused,
                "properties": {
                    **{key: value for key, value in rendered.items() if key not in not_applied},
                    identity_property: identity,
                },
                **({"not_applied": not_applied} if not_applied else {}),
                "relationship_id": str(relationship.id),
                "relationship_type": relationship_type,
                **({"state": requested_state} if requested_state is not None else {}),
                **({"links": item_links} if links else {}),
            }
        )
    return {
        "kind": "upsert_related_entities",
        "parameter": parameter,
        "entity_type": entity_type,
        "relationship_type": relationship_type,
        "entities": resolved,
        "entity_count": len(resolved),
    }


def _requested_states(
    session: Session,
    run: OntologyOperationRun,
    entity_type: str,
    effect: dict[str, Any],
    items: list[dict[str, Any]],
) -> list[str | None]:
    field = effect.get("state_item_field")
    fixed = effect.get("state")
    if field is None and fixed is None:
        return [None] * len(items)
    definition = active_entity_type_named(
        session, tenant_id=run.tenant_id, project_id=run.project_id, name=entity_type
    )
    if definition is None:
        raise OperationValidationError(f"related entity type {entity_type!r} is not active")
    if fixed is not None:
        state = require_starting_state(definition, fixed, field="upsert_related_entities.state")
        return [state] * len(items)
    if not definition.operational_config.get("enabled"):
        raise OperationValidationError("state_item_field requires an operational related type")
    allowed = state_names(definition)
    states: list[str | None] = []
    for index, item in enumerate(items):
        item_state = item.get(field) if isinstance(field, str) else None
        if not isinstance(item_state, str) or item_state not in allowed:
            raise OperationValidationError(
                f"{effect['parameter']}[{index}].{field} must name a declared state"
            )
        states.append(item_state)
    return states


def validate_reported_related_items(
    operation_type: OntologyOperationTypeDefinition, reported: dict[str, Any]
) -> None:
    """Check reported collections the way their ``upsert_related_entities`` effect will.

    Run when an agent reports, so a duplicate identity or a missing identity
    field comes back to the agent as a correctable rejection. Checked only at
    apply time, the agent had already finished and the run failed with
    verified facts in hand that nobody could fix.
    """
    from backend.modules.ontology.operations.effects import declared_effects

    for effect in declared_effects(operation_type):
        if not isinstance(effect, dict) or effect.get("kind") != "upsert_related_entities":
            continue
        parameter = str(effect.get("parameter") or "").strip()
        if parameter in reported:
            _validated_items(reported[parameter], effect, related_item_links(effect))


def _validated_items(
    raw_items: Any, effect: dict[str, Any], links: list[ItemLink]
) -> list[dict[str, Any]]:
    parameter = str(effect.get("parameter") or "").strip()
    if not isinstance(raw_items, list) or not raw_items:
        raise OperationValidationError(
            f"upsert_related_entities parameter {parameter!r} must be a non-empty array"
        )
    max_items = effect.get("max_items", 100)
    if not isinstance(max_items, int) or isinstance(max_items, bool) or not 1 <= max_items <= 5000:
        raise OperationValidationError("upsert_related_entities max_items is invalid")
    if len(raw_items) > max_items:
        raise OperationValidationError(
            f"upsert_related_entities parameter {parameter!r} exceeds max_items={max_items}"
        )
    identity_field = str(effect["identity_field"])
    required = {
        identity_field,
        str(effect["canonical_name_field"]),
        *[str(value) for value in effect.get("required_item_fields") or []],
    }
    items: list[dict[str, Any]] = []
    seen_identities: set[str] = set()
    for index, raw_item in enumerate(raw_items):
        if not isinstance(raw_item, dict):
            raise OperationValidationError(f"{parameter}[{index}] must be an object")
        item = dict(raw_item)
        missing = [field for field in sorted(required) if not _present(item.get(field))]
        if missing:
            raise OperationValidationError(
                f"{parameter}[{index}] is missing required fields: {', '.join(missing)}"
            )
        validate_item_link_values(links, item, parameter=parameter, index=index)
        identity = _normalized_identity(item[identity_field])
        if identity in seen_identities:
            raise OperationValidationError(
                f"{parameter}[{index}] duplicates identity {identity!r}: each item's "
                f"{identity_field} must be unique (compared ignoring case), so give this "
                "item a distinct one or drop it if it repeats an earlier item"
            )
        seen_identities.add(identity)
        items.append(item)
    return items


def _lock_identity_keys(
    session: Session,
    *,
    run: OntologyOperationRun,
    entity_type: str,
    identity_property: str,
    identities: list[str],
) -> None:
    """Serialize concurrent upserts of the same project-scoped identities.

    Locks are transaction-scoped and acquired in sorted order so two runs with
    the same contacts in different array orders cannot deadlock each other.
    """

    scope = current_project_branch_id()
    for identity in sorted(identities):
        material = ":".join(
            (
                str(run.tenant_id or "global"),
                str(run.project_id),
                str(scope or "live"),
                entity_type,
                identity_property,
                identity,
            )
        )
        lock_key = int.from_bytes(
            hashlib.blake2b(material.encode("utf-8"), digest_size=8).digest(),
            byteorder="big",
            signed=True,
        )
        session.exec(select(func.pg_advisory_xact_lock(lock_key))).one()


def _present(value: Any) -> bool:
    return value is not None and (not isinstance(value, str) or bool(value.strip()))
