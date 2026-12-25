"""Typed frontier traversal over the indexed canonical graph, without layout hydration."""

from __future__ import annotations

import uuid
from collections import defaultdict
from time import monotonic

from fastapi import HTTPException
from sqlalchemy import and_, or_
from sqlmodel import Session, col, select

from backend.core.ontology.owner_scope import owner_main_scope
from backend.models.workspaces.network_graph_projections import (
    NetworkGraphProjection,
    NetworkGraphProjectionEdge,
    NetworkGraphProjectionNode,
)
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.dependency_contracts import DependencyRequest
from backend.modules.ontology.entity_ordering import parse_entity_order
from backend.modules.ontology.entity_visibility import entity_visibility
from backend.modules.permissions.data_access.record_admission import hidden_ids


def traverse_dependencies(
    session: Session,
    *,
    projection: NetworkGraphProjection,
    request: DependencyRequest,
) -> dict:
    """Expand each (entity, state) once; denied bridges are never followed.

    Projected nodes and edges are only candidates: an entity counts when the
    caller can read it now (row-level security, plus ``embed`` for a public
    read), and an edge when its relationship row is readable now. A hidden
    entity or relationship is never followed.

    Rules define a finite-state walk rather than an undirected radius. This
    follows the relevant dependency chain without spilling into other products
    sharing a material. Cycles terminate through the visited state pairs. Bounds
    fail explicitly: an incomplete dependency result must never look complete.
    """
    deadline = monotonic() + 10
    node_cache: dict[uuid.UUID, str | None] = {}
    edge_cache: dict[uuid.UUID, bool] = {}

    node_projects: dict[uuid.UUID, uuid.UUID] = {}

    def visible(ids: set[uuid.UUID]) -> dict[uuid.UUID, str]:
        missing = ids.difference(node_cache)
        if missing:
            projected = dict(
                session.exec(
                    select(
                        col(NetworkGraphProjectionNode.entity_id),
                        col(NetworkGraphProjectionNode.entity_project_id),
                    ).where(
                        col(NetworkGraphProjectionNode.projection_id) == projection.id,
                        col(NetworkGraphProjectionNode.entity_id).in_(missing),
                    )
                ).all()
            )
            by_owner: dict[uuid.UUID, list[uuid.UUID]] = defaultdict(list)
            for entity_id, owner_id in projected.items():
                by_owner[owner_id or projection.project_id].append(entity_id)
            node_cache.update(dict.fromkeys(missing))
            # An entity of another project is read on that project's Main, as its
            # owner would read it (rule 3), and carries that project's id.
            for owner_id, owned_ids in by_owner.items():
                with owner_main_scope(owner_id, session):
                    query = entity_visibility(
                        session,
                        project_id=owner_id,
                        tenant_id=projection.tenant_id,
                        entity_ids=owned_ids,
                        world_only=False,
                    )
                    rows = query.page(
                        order=parse_entity_order(None, definitions_by_name={}),
                        limit=len(owned_ids),
                    )
                for row in rows:
                    node_cache[row.entity_id] = row.entity_type
                    node_projects[row.entity_id] = owner_id
        return {id: kind for id in ids if (kind := node_cache.get(id)) is not None}

    def allowed_edges(rows: list[NetworkGraphProjectionEdge]) -> list[NetworkGraphProjectionEdge]:
        unknown = [r for r in rows if r.relationship_id not in edge_cache]
        if unknown:
            denied = hidden_ids(
                session,
                projection.project_id,
                AssetKind.RELATIONSHIP,
                [r.relationship_id for r in unknown],
            )
            for row in unknown:
                edge_cache[row.relationship_id] = row.relationship_id not in denied
        return [r for r in rows if edge_cache[r.relationship_id]]

    rules = defaultdict(list)
    for rule in request.rules:
        rules[rule.state].append(rule)
    roots = visible(set(request.entity_ids))
    if len(roots) != len(set(request.entity_ids)):
        raise HTTPException(404, "Dependency root not found")
    if len(roots) > request.max_nodes:
        raise HTTPException(413, "Dependency node budget exceeded")
    selected = dict(roots)
    frontier = {(id, request.start_state) for id in roots}
    visited = set(frontier)
    edges: dict[uuid.UUID, dict] = {}
    memberships = defaultdict(set)
    for id in roots:
        memberships[request.start_state].add(id)

    for _ in range(request.max_hops):
        if monotonic() > deadline:
            raise HTTPException(503, "Dependency traversal timed out; narrow the traversal")
        active = defaultdict(set)
        for id, state in frontier:
            for rule in rules[state]:
                active[(rule.relationship_type, rule.direction)].add(id)
        if not active:
            frontier = set()
            break
        clauses = []
        for (kind, direction), ids in active.items():
            endpoint = (
                NetworkGraphProjectionEdge.from_entity_id
                if direction == "outbound"
                else NetworkGraphProjectionEdge.to_entity_id
            )
            clauses.append(
                and_(
                    col(endpoint).in_(ids),
                    col(NetworkGraphProjectionEdge.relationship_type) == kind,
                )
            )
        rows = list(
            session.exec(
                select(NetworkGraphProjectionEdge)
                .where(
                    col(NetworkGraphProjectionEdge.projection_id) == projection.id,
                    or_(*clauses),
                )
                .order_by(col(NetworkGraphProjectionEdge.relationship_id))
                .limit(request.max_edges + 1)
            ).all()
        )
        if len(rows) > request.max_edges:
            raise HTTPException(413, "Dependency edge budget exceeded; narrow the traversal")
        rows = allowed_edges(rows)
        by_endpoint = defaultdict(list)
        for row in rows:
            by_endpoint[(row.from_entity_id, row.relationship_type, "outbound")].append(
                (row.to_entity_id, row)
            )
            by_endpoint[(row.to_entity_id, row.relationship_type, "inbound")].append(
                (row.from_entity_id, row)
            )
        candidates = []
        for id, state in frontier:
            for rule in rules[state]:
                for neighbor, row in by_endpoint[(id, rule.relationship_type, rule.direction)]:
                    candidates.append((neighbor, rule, row))
        permitted = visible({id for id, _, _ in candidates})
        next_frontier = set()
        for id, rule, row in candidates:
            entity_kind = permitted.get(id)
            if entity_kind is None or (rule.entity_types and entity_kind not in rule.entity_types):
                continue
            selected[id] = entity_kind
            edges[row.relationship_id] = {
                "id": str(row.relationship_id),
                "from_entity_id": str(row.from_entity_id),
                "to_entity_id": str(row.to_entity_id),
                "relationship_type": row.relationship_type,
            }
            memberships[rule.next_state].add(id)
            pair = (id, rule.next_state)
            if pair not in visited:
                next_frontier.add(pair)
                visited.add(pair)
        if (
            len(selected) > request.max_nodes
            or len(edges) > request.max_edges
            or len(visited) > 20000
        ):
            raise HTTPException(413, "Dependency budget exceeded; narrow the traversal")
        frontier = next_frontier
        if not frontier:
            break
    if any(rules[state] for _, state in frontier):
        raise HTTPException(413, "Dependency depth budget exceeded; narrow the traversal")
    return {
        "nodes": [
            {
                "id": str(id),
                "entity_type": kind,
                "project_id": str(node_projects.get(id, projection.project_id)),
            }
            for id, kind in sorted(selected.items())
        ],
        "edges": [edges[id] for id in sorted(edges)],
        "states": {
            state: sorted(str(id) for id in ids) for state, ids in sorted(memberships.items())
        },
        "complete": True,
        "projection_id": str(projection.id),
        "signature": projection.graph_signature,
    }
