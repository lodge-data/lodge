"""Read model for recursive entity specialization facets."""

from __future__ import annotations

import uuid
from collections import OrderedDict
from typing import Any

from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import branch_scope_clause
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.modules.ontology.projection.contract import REVIEW_STATUS_ACCEPTED
from backend.modules.ontology.specialization import SPECIALIZATION_RELATIONSHIP_TYPE

DEFAULT_FACET_DEPTH = 12
DEFAULT_FACET_LIMIT = 500


def specialization_facet_map_for_entity(
    session: Session,
    entity: Entity,
    *,
    max_depth: int = DEFAULT_FACET_DEPTH,
    limit: int = DEFAULT_FACET_LIMIT,
) -> dict[str, Any]:
    """Return recursive inbound ``specialization_of`` descendants for an entity."""

    normalized_depth = max(1, max_depth)
    normalized_limit = max(1, limit)
    root_id = entity.id
    seen = {root_id}
    frontier = {root_id}
    facets: list[dict[str, Any]] = []
    truncated = False

    for depth in range(1, normalized_depth + 1):
        if not frontier:
            break
        rows = _children_for_parents(session, entity=entity, parent_ids=frontier)
        next_frontier: set[uuid.UUID] = set()
        for relationship, child in rows:
            if child.id in seen:
                continue
            seen.add(child.id)
            next_frontier.add(child.id)
            facets.append(_facet_payload(relationship, child, depth=depth))
            if len(facets) >= normalized_limit:
                truncated = True
                break
        if truncated:
            break
        frontier = next_frontier

    groups: OrderedDict[str, dict[str, Any]] = OrderedDict()
    for facet in facets:
        group_key = str(facet["group_key"])
        group = groups.setdefault(
            group_key,
            {
                "key": group_key,
                "label": _group_label(group_key),
                "count": 0,
                "facets": [],
            },
        )
        group["count"] += 1
        group["facets"].append(facet)

    return {
        "schema": "lodge.ontology.entity_facet_map.v1",
        "root_entity_id": str(root_id),
        "relationship_type": SPECIALIZATION_RELATIONSHIP_TYPE,
        "total_facets": len(facets),
        "max_depth": normalized_depth,
        "truncated": truncated,
        "groups": list(groups.values()),
    }


def _children_for_parents(
    session: Session,
    *,
    entity: Entity,
    parent_ids: set[uuid.UUID],
) -> list[tuple[EntityRelationship, Entity]]:
    stmt = (
        select(EntityRelationship, Entity)
        .join(Entity, col(Entity.id) == col(EntityRelationship.from_entity_id))
        .where(col(EntityRelationship.project_id) == entity.project_id)
        .where(col(EntityRelationship.relationship_type) == SPECIALIZATION_RELATIONSHIP_TYPE)
        .where(col(EntityRelationship.review_status) == REVIEW_STATUS_ACCEPTED)
        .where(col(EntityRelationship.to_entity_id).in_(list(parent_ids)))
        # Managed-pipeline test-run sandbox specialization edges never surface
        # in the live facet map; an in-scope read still sees its own rows.
        .where(branch_scope_clause(EntityRelationship))
        .where(col(Entity.archived_at).is_(None))
        .order_by(col(Entity.entity_type), col(Entity.canonical_name), col(Entity.id))
    )
    if entity.tenant_id is None:
        stmt = stmt.where(col(EntityRelationship.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(EntityRelationship.tenant_id) == entity.tenant_id)
    return list(session.exec(stmt).all())


def _facet_payload(
    relationship: EntityRelationship,
    child: Entity,
    *,
    depth: int,
) -> dict[str, Any]:
    group_key = _facet_group_key(relationship, child)
    return {
        "entity_id": str(child.id),
        "canonical_name": child.canonical_name,
        "entity_type": child.entity_type,
        "mention_count": child.mention_count,
        "depth": depth,
        "parent_entity_id": str(relationship.to_entity_id),
        "relationship_id": str(relationship.id),
        "relationship_type": relationship.relationship_type,
        "group_key": group_key,
        "group_label": _group_label(group_key),
    }


def _facet_group_key(relationship: EntityRelationship, child: Entity) -> str:
    edge_properties = relationship.properties if isinstance(relationship.properties, dict) else {}
    entity_properties = child.properties if isinstance(child.properties, dict) else {}
    raw = edge_properties.get("specialization_kind") or entity_properties.get("specialization_kind")
    if isinstance(raw, str) and raw.strip():
        return _normalize_group_key(raw)
    return _normalize_group_key(child.entity_type or "facet")


def _normalize_group_key(value: str) -> str:
    normalized = "_".join(value.strip().lower().replace("-", "_").split())
    return normalized or "facet"


def _group_label(value: str) -> str:
    words = value.replace("_", " ").strip()
    return words[:1].upper() + words[1:] if words else "Facet"


__all__ = [
    "DEFAULT_FACET_DEPTH",
    "DEFAULT_FACET_LIMIT",
    "specialization_facet_map_for_entity",
]
