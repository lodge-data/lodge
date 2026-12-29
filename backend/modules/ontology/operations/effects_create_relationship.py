"""Create local and declared cross-project relationships with operation provenance."""

from __future__ import annotations

from typing import Any

from sqlmodel import Session

from backend.core.ontology.registry.relationships import (
    create_relationship as registry_create_relationship,
)
from backend.core.ontology.registry.relationships import (
    create_relationships as registry_create_relationships,
)
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.ontology_operations import (
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)
from backend.models.knowledge.relationship_type_definitions import RelationshipTypeDefinition
from backend.modules.ontology.operations.effects_context import _EffectContext
from backend.modules.ontology.operations.effects_lineage import (
    _record_operation_relationship_lineage,
)
from backend.modules.ontology.operations.effects_parsing import _required_type_name
from backend.modules.ontology.operations.effects_refs import (
    _render_property_map,
    _resolve_entity_ref,
    is_multi_ref,
    multi_ref_fields,
    resolve_effect_entities,
)
from backend.modules.ontology.operations.effects_type_lookup import (
    _active_relationship_type,
    _validate_relationship_endpoint_types,
)
from backend.modules.ontology.operations.foreign_endpoints import declared_endpoint_pairs
from backend.modules.ontology.projection.contract import ProjectionEnvelope


def execute_create_relationship(
    session: Session,
    operation_type: OntologyOperationTypeDefinition,
    run: OntologyOperationRun,
    context: _EffectContext,
    effect: dict[str, Any],
    envelope: ProjectionEnvelope | None,
    effect_index: int,
) -> dict[str, Any]:
    relationship_type = _required_type_name(
        effect.get("relationship_type"),
        "relationship_type",
    )
    props = _render_property_map(effect.get("properties"), run, context)
    definition = _active_relationship_type(
        session, project_id=run.project_id, tenant_id=run.tenant_id, name=relationship_type
    )
    if definition.from_type_project_id or definition.to_type_project_id:
        pairs = declared_endpoint_pairs(session, run, context, effect, definition)
    else:
        pairs = local_endpoint_pairs(session, run, context, effect)
    # Every pair is checked before any link is written, so a run never
    # links part of a list. A fan-out repeats one type pair, checked once.
    for from_type, to_type in {(a.entity_type, b.entity_type) for a, b in pairs}:
        _validate_relationship_endpoint_types(
            session,
            operation_type=operation_type,
            relationship_type=relationship_type,
            from_entity_type=from_type,
            to_entity_type=to_type,
        )
    relationships = _write_links(session, run, definition, pairs, props, envelope)
    created = []
    for relationship in relationships:
        # A new link already carries ``props``; a reused one gains them here.
        merged = {**dict(relationship.properties or {}), **props}
        if merged != relationship.properties:
            relationship.properties = merged
            session.add(relationship)
        _record_operation_relationship_lineage(
            session,
            run=run,
            relationship=relationship,
            effect_index=effect_index,
            foreign_target=definition.to_type_project_id is not None,
        )
        created.append(
            {
                "relationship_id": str(relationship.id),
                "from_entity_id": str(relationship.from_entity_id),
                "to_entity_id": str(relationship.to_entity_id),
            }
        )
    base = {
        "kind": "create_relationship",
        "relationship_type": relationship_type,
        "properties": props,
    }
    return (
        {**base, "relationships": created} if multi_ref_fields(effect) else {**base, **created[0]}
    )


def _write_links(
    session: Session,
    run: OntologyOperationRun,
    definition: RelationshipTypeDefinition,
    pairs: list[tuple[Entity, Entity]],
    props: dict[str, Any],
    envelope: ProjectionEnvelope | None,
) -> list[EntityRelationship]:
    """One link per pair, or per pair and qualifier values when the type names some."""
    ids = [(from_entity.id, to_entity.id) for from_entity, to_entity in pairs]
    if not definition.qualifier_discriminators:
        return registry_create_relationships(
            session, run.project_id, ids, definition.name, props, projection_envelope=envelope
        )
    return [
        registry_create_relationship(
            session,
            run.project_id,
            from_id,
            to_id,
            definition.name,
            props,
            projection_envelope=envelope,
            qualifier_discriminators=definition.qualifier_discriminators,
        )
        for from_id, to_id in ids
    ]


def local_endpoint_pairs(
    session: Session,
    run: OntologyOperationRun,
    context: _EffectContext,
    effect: dict[str, Any],
) -> list[tuple[Entity, Entity]]:
    """``(from, to)`` for each link a relationship effect names.

    At most one side names several records (checked at authoring); every
    record ``exclude_refs`` names is left out of that side.
    """
    exclude = effect.get("exclude_refs")
    if is_multi_ref(effect.get("to_ref")):
        from_entity = _resolve_entity_ref(session, run, context, effect.get("from_ref"))
        return [
            (from_entity, to_entity)
            for to_entity in resolve_effect_entities(
                session, run, context, effect.get("to_ref"), exclude
            )
        ]
    to_entity = _resolve_entity_ref(session, run, context, effect.get("to_ref"))
    return [
        (from_entity, to_entity)
        for from_entity in resolve_effect_entities(
            session, run, context, effect.get("from_ref"), exclude
        )
    ]
