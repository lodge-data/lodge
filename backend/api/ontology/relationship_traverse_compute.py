"""Compute one relationship traversal response, caller-governed.

The walk itself is ``modules/ontology/read_models/relationship_traversal``. This
module decides who may start it and what leaves it: the start entities and every
entity the walk reached pass the same entity visibility the directory applies
(row-level security on the caller's governed session, branch and revision
scope, plus ``embed`` for a public read) before they, or an edge touching them,
are returned.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from typing import Any

from sqlmodel import Session

from backend.api.ontology.relationship_traverse_models import RelationshipTraverseRequest
from backend.modules.ontology.entity_ordering import parse_entity_order
from backend.modules.ontology.entity_visibility import entity_visibility
from backend.modules.ontology.entity_visibility_models import EntityPageRow
from backend.modules.ontology.read_models.entity_windows import CanonicalRowSerializer
from backend.modules.ontology.read_models.relationship_traversal import (
    Traversal,
    TraversalPlan,
    TraversalScope,
    restrict_to_visible,
    traverse,
)

TRAVERSE_SURFACE = "ontology.traverse_relationships"


def _visible_rows(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    entity_ids: Sequence[uuid.UUID],
    entity_types: Sequence[str] | None,
) -> dict[uuid.UUID, EntityPageRow]:
    """The given entities the caller may read, as summary rows, in one statement."""

    if not entity_ids:
        return {}
    visibility = entity_visibility(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
        entity_types=entity_types or None,
        entity_ids=list(dict.fromkeys(entity_ids)),
    )
    return {
        row.entity_id: row
        for row in visibility.page(
            order=parse_entity_order(None, definitions_by_name={}), limit=len(entity_ids)
        )
    }


def compute_traversal(
    session: Session,
    body: RelationshipTraverseRequest,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """The traversal response and the disclosure details its read records."""

    readable_starts = _visible_rows(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
        entity_ids=body.start_entity_ids,
        entity_types=body.entity_types,
    )
    # Request order; an id the caller cannot read is dropped without a trace.
    starts = [entity_id for entity_id in body.start_entity_ids if entity_id in readable_starts]
    starts = list(dict.fromkeys(starts))
    plan = TraversalPlan(
        start_entity_ids=starts,
        relationship_types=body.relationship_types,
        direction=body.direction,
        max_depth=body.max_depth,
        max_edges=body.max_edges,
        entity_types=body.entity_types or (),
    )
    walk = (
        traverse(
            session,
            TraversalScope(
                project_id=project_id,
                tenant_id=tenant_id,
                as_of=body.valid_at,
                valid_from=body.valid_from,
                valid_to=body.valid_to,
            ),
            plan,
        )
        if starts
        else Traversal()
    )
    node_rows = _visible_rows(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
        entity_ids=list(walk.node_depths),
        entity_types=body.entity_types,
    )
    walk = restrict_to_visible(walk, plan, set(node_rows))
    serializer = CanonicalRowSerializer(
        session,
        [edge.row for edge in walk.edges],
        project_id=project_id,
        tenant_id=tenant_id,
        view=body.view,
    )
    edges = []
    for edge in walk.edges:
        payload = serializer.serialize(edge.row, None)
        if payload is not None:
            edges.append({**payload, "depth": edge.depth})
    entities = (
        [
            {
                "id": entity_id,
                "entity_type": node_rows[entity_id].entity_type,
                "canonical_name": node_rows[entity_id].canonical_name,
                "depth": depth,
            }
            for entity_id, depth in walk.node_depths.items()
        ]
        if body.include_entities
        else []
    )
    payload = {
        "start_entity_ids": [entity_id for entity_id in starts if entity_id in node_rows],
        "edges": edges,
        "entities": entities,
        "depth_reached": walk.depth_reached,
        "truncated": walk.truncated is not None,
        "truncated_reason": walk.truncated,
    }
    disclosure = {
        "traversal": True,
        "entity_count": len(walk.node_depths),
        "relationship_count": len(edges),
    }
    return payload, disclosure


__all__ = ["TRAVERSE_SURFACE", "compute_traversal"]
