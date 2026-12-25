"""Capture sources whose values or existence selected an ontology query result."""

import uuid

from sqlmodel import col

from backend.models.knowledge.entities import EntityRelationship
from backend.modules.managed_pipelines.ontology_query_filters import (
    inherited_object_states,
    linked_to_probe,
    parse_linked_to,
    parse_query_property_filters,
)


def query_sources(session, project, config: dict, rows: list[dict]) -> list[dict]:
    predicate_fields = {
        item.key for item in parse_query_property_filters(config.get("property_filters"))
    }
    if config.get("identity_filter"):
        predicate_fields.add("_tabular")
    sources = [
        {
            "asset_kind": "entity",
            "asset_id": row["entity_id"],
            "properties": sorted(
                {"canonical_name", "entity_type", *row["properties"], *predicate_fields}
            ),
        }
        for row in rows
    ]
    spec = parse_linked_to(config.get("linked_to"))
    if not rows or spec is None:
        return sources
    ids = [uuid.UUID(row["entity_id"]) for row in rows]
    inherited_states = (
        inherited_object_states(session, project_id=project.id, tenant_id=project.tenant_id)
        if spec.target_object_state is not None
        else None
    )
    relationships, endpoints = set(), set()
    for direction, side, other in (
        ("outgoing", EntityRelationship.from_entity_id, EntityRelationship.to_entity_id),
        ("incoming", EntityRelationship.to_entity_id, EntityRelationship.from_entity_id),
    ):
        if spec.direction not in ("either", direction):
            continue
        # The same admitted probe that selected rows supplies their exact edge
        # and endpoint evidence, under the renderer's project publication fence.
        probe = linked_to_probe(
            spec,
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_side=col(side),
            other_side=col(other),
            candidate=col(side),
            tag=direction,
            inherited_states=inherited_states,
        ).where(col(side).in_(ids))
        for relationship_id, endpoint_id in session.exec(probe).all():
            relationships.add(relationship_id)
            endpoints.add(endpoint_id)
    sources.extend(
        {
            "asset_kind": "relationship",
            "asset_id": str(value),
            "properties": ["relationship_type", "from_entity_id", "to_entity_id"],
        }
        for value in sorted(relationships)
    )
    sources.extend(
        {"asset_kind": "entity", "asset_id": str(value), "properties": ["entity_type"]}
        for value in sorted(endpoints)
    )
    return sources
