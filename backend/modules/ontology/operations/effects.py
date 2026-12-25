"""Typed graph effects for ontology operation execution."""

from __future__ import annotations

import logging
from typing import Any

from sqlmodel import Session, col, select

from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.ontology_operations import (
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)
from backend.modules.assets import AssetKind
from backend.modules.ontology.computed_values.inputs import recording_operation_inputs
from backend.modules.ontology.operations.authority import (
    run_effect_scope,
    run_write_authority,
)
from backend.modules.ontology.operations.effect_shapes import EFFECT_KINDS, STATE_EFFECT_KINDS
from backend.modules.ontology.operations.effects_context import _EffectContext
from backend.modules.ontology.operations.effects_create_entity import execute_create_entity
from backend.modules.ontology.operations.effects_create_relationship import (
    execute_create_relationship,
    local_endpoint_pairs,
)
from backend.modules.ontology.operations.effects_lineage import (
    _record_operation_entity_lineage,
    _record_operation_relationship_lineage,
)
from backend.modules.ontology.operations.effects_numeric import execute_numeric_adjustment
from backend.modules.ontology.operations.effects_parsing import (
    _required_type_name,
)
from backend.modules.ontology.operations.effects_refs import (
    _render_property_map,
    _resolve_entity_ref,
    _resolve_entity_refs,
    _resolve_relationship_ref,
    is_multi_ref,
    multi_ref_fields,
    resolve_effect_entities,
)
from backend.modules.ontology.operations.effects_related_entities import (
    execute_upsert_related_entities,
)
from backend.modules.ontology.operations.effects_state import (
    is_state_binding,
    render_effect_state,
)
from backend.modules.ontology.operations.effects_writes import (
    _apply_entity_state_update,
    _mark_operation_write,
    swap_entity_properties,
    write_effect_properties,
)
from backend.modules.ontology.operations.errors import OperationValidationError
from backend.modules.ontology.operations.object_state import (
    delete_branch_relationship,
    ensure_branch_entity,
    ensure_branch_relationship,
)
from backend.modules.ontology.operations.person_decision import person_decisions
from backend.modules.ontology.operations.query_filters import tenant_filter
from backend.modules.ontology.projection.contract import (
    ProjectionEnvelope,
    complete_projection_run,
    start_projection_run,
)

logger = logging.getLogger(__name__)

# Re-exported for backward compatibility: private symbols tests patch/import
# directly off this module (see backend/tests/unit/ontology/test_linked_entity_ref.py and
# test_multi_recipient_outreach.py).
__all__ = [
    "declared_effects",
    "execute_effect_schema",
    "_EffectContext",
    "_resolve_entity_ref",
    "_resolve_entity_refs",
    "_record_operation_entity_lineage",
    "_record_operation_relationship_lineage",
]


def declared_effects(operation_type: OntologyOperationTypeDefinition) -> list[Any]:
    """The effects an operation type declares, or an empty list.

    Three call sites ask this question -- the inline path here, and the two
    deferred adapters that have to know whether there is anything to apply
    before they decide what a silent adapter means.
    """

    schema = operation_type.effect_schema or {}
    from backend.modules.ontology.operations.effect_shapes import validate_effect_shape

    validate_effect_shape(schema)
    effects = schema.get("effects") if isinstance(schema, dict) else None
    return list(effects) if isinstance(effects, list) else []


def execute_effect_schema(
    session: Session,
    *,
    operation_type: OntologyOperationTypeDefinition,
    run: OntologyOperationRun,
    target: Entity,
) -> dict[str, Any]:
    """Apply the operation type's typed graph effects for real, on Main or a branch."""
    with (
        run_effect_scope(session, run),
        recording_operation_inputs(session, operation_type=operation_type, run=run, target=target),
    ):
        return _execute_effect_schema_scoped(
            session, operation_type=operation_type, run=run, target=target
        )


def _execute_effect_schema_scoped(
    session: Session,
    *,
    operation_type: OntologyOperationTypeDefinition,
    run: OntologyOperationRun,
    target: Entity,
) -> dict[str, Any]:
    effects = declared_effects(operation_type)
    if not effects:
        return {"applied": []}

    if any(
        isinstance(effect, dict) and effect.get("kind") == "adjust_target_numeric_properties"
        for effect in effects
    ):
        target = ensure_branch_entity(session, target)
        session.flush()
        target = session.exec(
            select(Entity)
            .where(Entity.id == target.id)
            .with_for_update(key_share=True)
            .execution_options(populate_existing=True)
        ).one()
    context = _EffectContext(target=target, session=session)
    applied: list[dict[str, Any]] = []
    source_locator = {
        "kind": "ontology_operation",
        "operation_type_id": str(operation_type.id),
        "operation_run_id": str(run.id),
    }
    projection_run, envelope = start_projection_run(
        session,
        project_id=run.project_id,
        tenant_id=run.tenant_id,
        source_asset_kind=AssetKind.ONTOLOGY_OPERATION,
        source_asset_id=run.id,
        source_locator=source_locator,
        trigger_kind="ontology_operation",
        projector_id=f"ontology_operation:{operation_type.name}",
        write_scope=f"ontology_operation:{run.id}",
        actor_id=run.executed_by,
        metadata={"operation_type_id": str(operation_type.id)},
    )
    for idx, effect in enumerate(effects):
        if not isinstance(effect, dict):
            raise OperationValidationError(f"effect_schema.effects[{idx}] must be an object")
        applied.append(
            _execute_effect(
                session,
                operation_type=operation_type,
                run=run,
                context=context,
                effect=effect,
                envelope=envelope,
                effect_index=idx,
            )
        )
    complete_projection_run(
        session,
        projection_run,
        metadata={"operation_run_id": str(run.id), "effect_count": len(applied)},
    )
    if any(entry.get("kind") in _GRAPH_SHAPE_EFFECT_KINDS for entry in applied):
        _refresh_network_projection(session, run)
    return {"applied": applied}


# Effect kinds that add or remove nodes/edges of the entity graph.
# Property/state updates keep the graph shape unchanged and don't need a
# recompute. delete_relationship is included because a hard-deleted edge
# leaves no updated_at trace for the read-path staleness check to catch.
_GRAPH_SHAPE_EFFECT_KINDS = frozenset(
    {"create_entity", "upsert_related_entities", "create_relationship", "delete_relationship"}
)


def _refresh_network_projection(session: Session, run: OntologyOperationRun) -> None:
    """Invalidate the precomputed network projection after graph writes.

    Operation-created world entities and relationships would otherwise stay
    off the network graph until an unrelated recompute fires (same gap the
    agent materialize tool closes for its own writes). Refresh failures never
    fail the operation; the helper logs them.
    """
    # Lazy import: asset registration in the asset_graph package imports
    # ontology projection modules at load time.
    from backend.modules.asset_graph.assets.network_graph_projection import (
        refresh_network_projection_after_write,
    )

    refresh_network_projection_after_write(
        session,
        project_id=run.project_id,
        source="ontology_operation_effects",
    )


def _execute_effect(
    session: Session,
    *,
    operation_type: OntologyOperationTypeDefinition,
    run: OntologyOperationRun,
    context: _EffectContext,
    effect: dict[str, Any],
    envelope: ProjectionEnvelope | None,
    effect_index: int,
) -> dict[str, Any]:
    kind = str(effect.get("kind") or "")
    if kind == "update_target_properties":
        target_entity = context.target
        props = _render_property_map(effect.get("properties"), run, context)
        target_entity = ensure_branch_entity(session, target_entity)
        context.target = target_entity
        written = write_effect_properties(
            session,
            run=run,
            entity=target_entity,
            properties=props,
            decisions=person_decisions(run, effect.get("properties") or {}),
            authority=run_write_authority(session, run),
            envelope=envelope,
            effect_index=effect_index,
            effective_at=context.applied_at,
        )
        return {"kind": kind, "entity_id": str(target_entity.id), **written}

    if kind == "adjust_target_numeric_properties":
        return execute_numeric_adjustment(
            session,
            run=run,
            context=context,
            effect=effect,
            envelope=envelope,
            effect_index=effect_index,
        )

    if kind == "swap_entity_properties":
        raw_properties = effect.get("properties")
        property_names = [str(name) for name in raw_properties or []]
        other = _resolve_entity_ref(session, run, context, effect.get("entity_ref"))
        result = swap_entity_properties(
            session,
            left=context.target,
            right=other,
            property_names=property_names,
            decisions=person_decisions(
                run, dict.fromkeys(property_names), refs=[effect.get("entity_ref")]
            ),
            run=run,
            envelope=envelope,
            effect_index=effect_index,
        )
        return {"kind": kind, **result}

    if kind == "create_entity":
        return execute_create_entity(
            session,
            operation_type=operation_type,
            run=run,
            context=context,
            effect=effect,
            kind=kind,
            envelope=envelope,
            effect_index=effect_index,
        )

    if kind == "upsert_related_entities":
        return execute_upsert_related_entities(
            session,
            operation_type=operation_type,
            run=run,
            context=context,
            effect=effect,
            envelope=envelope,
            effect_index=effect_index,
        )

    if kind in STATE_EFFECT_KINDS:
        return _execute_entity_update(
            session,
            run=run,
            context=context,
            effect=effect,
            kind=kind,
            envelope=envelope,
            effect_index=effect_index,
        )

    if kind == "create_relationship":
        return execute_create_relationship(
            session, operation_type, run, context, effect, envelope, effect_index
        )

    if kind in {"update_relationship", "delete_relationship"}:
        # A ``relationship_ref`` never fans out (refused at authoring).
        fans_out = _fans_out(effect)
        relationships = (
            _fanned_relationships(session, run, context, effect)
            if fans_out
            else [_resolve_relationship_ref(session, run, context, effect)]
        )
        props = (
            {}
            if kind == "delete_relationship"
            else _render_property_map(effect.get("properties"), run, context)
        )
        applied = [
            _apply_relationship_effect(
                session,
                kind=kind,
                relationship=relationship,
                props=props,
                envelope=envelope,
            )
            for relationship in relationships
        ]
        return {"kind": kind, "relationships": applied} if fans_out else applied[0]

    raise OperationValidationError(
        f"unsupported effect kind {kind!r}; use one of {', '.join(sorted(EFFECT_KINDS))}"
    )


def _fans_out(effect: dict[str, Any]) -> bool:
    """Whether an effect's refs may name several records."""
    return bool(multi_ref_fields(effect))


def _fanned_relationships(
    session: Session,
    run: OntologyOperationRun,
    context: _EffectContext,
    effect: dict[str, Any],
) -> list[EntityRelationship]:
    """The existing links a fanned-out update or delete names; a missing one is skipped.

    "Unlink every alert the person picked" means the links that exist: one
    already gone is the state the action asks for, not a failure.
    """
    relationship_type = _required_type_name(effect.get("relationship_type"), "relationship_type")
    pairs = local_endpoint_pairs(session, run, context, effect)
    if not pairs:
        return []
    # One side is a single record, so the IN product is exactly these pairs.
    stmt = select(EntityRelationship).where(
        EntityRelationship.project_id == run.project_id,
        EntityRelationship.relationship_type == relationship_type,
        col(EntityRelationship.from_entity_id).in_({a.id for a, _ in pairs}),
        col(EntityRelationship.to_entity_id).in_({b.id for _, b in pairs}),
    )
    by_pair = {
        (row.from_entity_id, row.to_entity_id): row
        for row in session.exec(tenant_filter(stmt, EntityRelationship, run.tenant_id)).all()
    }
    return [by_pair[(a.id, b.id)] for a, b in pairs if (a.id, b.id) in by_pair]


def _apply_relationship_effect(
    session: Session,
    *,
    kind: str,
    relationship: EntityRelationship,
    props: dict[str, Any],
    envelope: ProjectionEnvelope | None,
) -> dict[str, Any]:
    if kind == "delete_relationship":
        delete_branch_relationship(session, relationship)
        return {"kind": kind, "relationship_id": str(relationship.id)}
    relationship = ensure_branch_relationship(session, relationship)
    relationship.properties = {**dict(relationship.properties or {}), **props}
    _mark_operation_write(
        relationship,
        envelope,
        output_locator={"relationship_id": str(relationship.id)},
    )
    session.add(relationship)
    return {"kind": kind, "relationship_id": str(relationship.id), "properties": props}


def _execute_entity_update(
    session: Session,
    *,
    run: OntologyOperationRun,
    context: _EffectContext,
    effect: dict[str, Any],
    kind: str,
    envelope: ProjectionEnvelope | None,
    effect_index: int,
) -> dict[str, Any]:
    raw_ref = effect.get("entity_ref")
    ref = str(raw_ref or "target")
    raw_state = effect.get("state")
    if is_state_binding(raw_state) and ref != "target":
        # A bound state is chosen by the run's own output; it may only ever
        # move the operation's target, never an entity that output names.
        raise OperationValidationError("a bound effect state may only change the target")
    state = render_effect_state(raw_state, run, context)
    if state is None and is_state_binding(raw_state):
        # The bound state is the effect's condition: unset means the run
        # decided nothing should change, so its properties are not written.
        return {
            "kind": kind,
            "entity_id": str(context.target.id),
            "properties": {},
            "state": None,
            "skipped": True,
        }
    props = _render_property_map(effect.get("properties"), run, context)
    # ``linked_all:<rel>`` fans this effect out to EVERY entity linked to the
    # target via that relationship (e.g. mark every ``drafted_to`` recipient
    # contacted). Every other ref names a single entity. Both paths run the
    # identical per-entity branch-aware write below.
    entities = resolve_effect_entities(session, run, context, raw_ref, effect.get("exclude_refs"))
    # Resolved once for the fan-out. It is a fact about the run, identical for
    # every entity, and the resolver is unmemoized in a worker -- so doing it
    # per entity would be three authz queries times the size of the fan-out.
    authority = run_write_authority(session, run)
    decisions = person_decisions(
        run,
        effect.get("properties") or {},
        refs=[raw_ref, *(effect.get("exclude_refs") or [])],
    )
    applied_entities = [
        _apply_entity_state_update(
            session,
            run,
            entity,
            kind=kind,
            props=props,
            decisions=decisions,
            state=state,
            is_target=entity is context.target,
            envelope=envelope,
            authority=authority,
            effect_index=effect_index,
            effective_at=context.applied_at,
        )
        for entity in entities
    ]
    if is_multi_ref(ref):
        # Fan-out shape: one aggregate entry describing every touched
        # entity (zero links => an empty ``entities`` list, a clean no-op).
        return {"kind": kind, "entity_ref": ref, "entities": applied_entities}
    # Single-entity refs keep the original flat shape.
    return applied_entities[0]
