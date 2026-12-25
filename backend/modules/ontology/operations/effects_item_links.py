"""Per-item links from an ``upsert_related_entities`` collection to existing records.

Each array item can name further records it belongs to, by entity id or by a
key property. Every named record is resolved for the whole collection before
the effect writes anything, so one unknown part number fails the run instead
of leaving some reservations linked and others not.
"""

from __future__ import annotations

from typing import Any

from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operations import (
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)
from backend.modules.ontology.operations.effect_shapes import ItemLink
from backend.modules.ontology.operations.effects_lineage import (
    _record_operation_relationship_lineage,
)
from backend.modules.ontology.operations.effects_parsing import _uuid_from_value
from backend.modules.ontology.operations.effects_refs import scoped_entity_by_id
from backend.modules.ontology.operations.effects_related_lookup import (
    RunBinder,
    _normalized_identity,
    _render_item_map,
    _upsert_relationship,
    entities_by_identities,
    require_identity_property_readable,
)
from backend.modules.ontology.operations.effects_type_lookup import (
    _validate_relationship_endpoint_types,
)
from backend.modules.ontology.operations.errors import OperationValidationError
from backend.modules.ontology.projection.contract import ProjectionEnvelope


def validate_item_link_values(
    links: list[ItemLink], item: dict[str, Any], *, parameter: str, index: int
) -> None:
    """Reject an item whose link fields are missing or malformed, before any lookup."""
    for link in links:
        value = item.get(link.item_field)
        where = f"{parameter}[{index}].{link.item_field}"
        if value is None or (isinstance(value, str) and not value.strip()):
            raise OperationValidationError(
                f"{where} is required to link the item to a {link.entity_type}"
            )
        if link.match == "id":
            _uuid_from_value(value, where)


def resolve_item_links(
    session: Session,
    *,
    operation_type: OntologyOperationTypeDefinition,
    run: OntologyOperationRun,
    related_entity_type: str,
    links: list[ItemLink],
    items: list[dict[str, Any]],
    parameter: str,
) -> list[list[Entity]]:
    """Return, per item, the existing entity each link points at (in ``links`` order).

    Every resolved record has the link's entity type and every upserted record
    has ``related_entity_type``, so each link's relationship endpoints and key
    readability are checked once, and each distinct value is looked up once.
    """
    for link in links:
        from_type, to_type = link.oriented(related_entity_type, link.entity_type)
        _validate_relationship_endpoint_types(
            session,
            operation_type=operation_type,
            relationship_type=link.relationship_type,
            from_entity_type=from_type,
            to_entity_type=to_type,
        )
        if link.match_property is not None:
            require_identity_property_readable(
                session,
                run=run,
                entity_type=link.entity_type,
                identity_property=link.match_property,
            )

    by_key = _matches_by_key(session, run=run, links=links, items=items)
    found: dict[tuple[str, str | None, str], Entity] = {}
    resolved: list[list[Entity]] = []
    for index, item in enumerate(items):
        row: list[Entity] = []
        for link in links:
            where = f"{parameter}[{index}].{link.item_field}"
            value = item[link.item_field]
            key = (
                link.entity_type,
                link.match_property,
                _normalized_identity(value)
                if link.match_property is not None
                else str(_uuid_from_value(value, where)),
            )
            if key not in found:
                found[key] = _lookup(
                    session, run=run, link=link, key=key[2], where=where, by_key=by_key
                )
            row.append(found[key])
        resolved.append(row)
    return resolved


def _matches_by_key(
    session: Session,
    *,
    run: OntologyOperationRun,
    links: list[ItemLink],
    items: list[dict[str, Any]],
) -> dict[tuple[str, str, str], Entity]:
    """Every record a property-matched link names, in one query per type and property."""
    wanted: dict[tuple[str, str], set[str]] = {}
    for link in links:
        if link.match_property is not None:
            wanted.setdefault((link.entity_type, link.match_property), set()).update(
                _normalized_identity(item[link.item_field]) for item in items
            )
    matches: dict[tuple[str, str, str], Entity] = {}
    for (entity_type, match_property), identities in wanted.items():
        for identity, entity in entities_by_identities(
            session,
            run=run,
            entity_type=entity_type,
            identity_property=match_property,
            identities=list(identities),
            readable_checked=True,
        ).items():
            matches[(entity_type, match_property, identity)] = entity
    return matches


def write_item_links(
    session: Session,
    *,
    run: OntologyOperationRun,
    bind_run: RunBinder,
    related: Entity,
    item: dict[str, Any],
    links: list[ItemLink],
    linked_entities: list[Entity],
    envelope: ProjectionEnvelope | None,
    effect_index: int,
) -> list[dict[str, Any]]:
    """Upsert one relationship per link between ``related`` and its resolved record."""
    written: list[dict[str, Any]] = []
    for link, linked in zip(links, linked_entities, strict=True):
        from_entity, to_entity = link.oriented(related, linked)
        relationship = _upsert_relationship(
            session,
            run=run,
            from_entity=from_entity,
            to_entity=to_entity,
            relationship_type=link.relationship_type,
            properties=_render_item_map(link.relationship_properties, item, bind_run),
            envelope=envelope,
        )
        _record_operation_relationship_lineage(
            session,
            run=run,
            relationship=relationship,
            effect_index=effect_index,
        )
        written.append(
            {
                "relationship_id": str(relationship.id),
                "relationship_type": link.relationship_type,
                "entity_id": str(linked.id),
                "entity_type": linked.entity_type,
                "canonical_name": linked.canonical_name,
            }
        )
    return written


def _lookup(
    session: Session,
    *,
    run: OntologyOperationRun,
    link: ItemLink,
    key: str,
    where: str,
    by_key: dict[tuple[str, str, str], Entity],
) -> Entity:
    if link.match_property is None:
        entity = scoped_entity_by_id(session, run, key, f"{where}: {link.entity_type} {key!r}")
        if entity.archived_at is not None:
            raise OperationValidationError(f"{where}: {link.entity_type} {key!r} was not found")
        if entity.entity_type != link.entity_type:
            raise OperationValidationError(
                f"{where}: {key!r} is a {entity.entity_type}, not a {link.entity_type}"
            )
        return entity
    match = by_key.get((link.entity_type, link.match_property, key))
    if match is None:
        raise OperationValidationError(
            f"{where}: no {link.entity_type} has {link.match_property}={key!r}"
        )
    return match


__all__ = ["resolve_item_links", "validate_item_link_values", "write_item_links"]
