"""Bounded, set-wise traversal of the canonical relationship graph.

A walk over a graph neighbourhood (a coaching lineage, an org chart, a supply
chain) used to be a client loop of one relationship read per hop. This module
walks it on the server with one statement per depth: every entity first reached
at the previous depth is the frontier, and the statement returns the canonical,
visible relationships that touch the frontier and have not been returned yet.

Visibility is not re-implemented here. The statement is the canonical
relationship read (``canonical_relationship_ctes_sql``) with the same guards the
filtered entity directory applies to its edges and endpoints
(``related_entity_visibility``): tenant, project, branch overlay, review state,
valid time and the operation's requirements on the edge and BOTH endpoints.
Row-level security withholds unreadable edges and endpoints inside the same
statement. Every guard runs before the ``LIMIT``, so an edge the caller cannot
see never occupies a slot, never moves the truncation flag and never leads the
walk to a neighbour.
"""

from __future__ import annotations

import uuid
from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal

from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_scope import current_project_branch_id
from backend.modules.ontology.identity_resolution.revisions.revision_sql import (
    effective_revision_membership_cte,
)
from backend.modules.ontology.read_models.relationship_type_filter import ANY_OF_TYPES
from backend.modules.ontology.read_models.revision_entity_lookup import (
    active_entity_graph_revision_id_for_project,
)
from backend.modules.ontology.read_models.revision_relationship_candidates import (
    canonical_relationship_ctes_sql,
    relationship_operation_params,
)
from backend.modules.ontology.read_models.revision_sql import CanonicalRelationshipRow
from backend.modules.ontology.related_entity_visibility import entity_members_ctes
from backend.modules.permissions.data_access.rules import AccessOperation

Direction = Literal["out", "in", "both"]
TruncationReason = Literal["max_edges", "max_depth"]

_FRONTIER = "frontier"
_CANDIDATE_ENDPOINT = {"out": "from_entity_id", "in": "to_entity_id", "both": "both"}


@dataclass(frozen=True)
class TraversalScope:
    """Who is reading and which slice of the graph they are reading."""

    project_id: uuid.UUID
    tenant_id: uuid.UUID | None
    operation: AccessOperation = "read"
    as_of: datetime | None = None
    valid_from: datetime | None = None
    valid_to: datetime | None = None


@dataclass(frozen=True)
class TraversalPlan:
    """What to walk: from where, along which relationships, how far."""

    start_entity_ids: Sequence[uuid.UUID]
    relationship_types: Sequence[str]
    direction: Direction
    max_depth: int
    max_edges: int
    entity_types: Sequence[str] = ()


@dataclass(frozen=True)
class TraversedEdge:
    row: CanonicalRelationshipRow
    depth: int


@dataclass
class Traversal:
    """The edges found, how deep the walk went and whether a bound stopped it."""

    edges: list[TraversedEdge] = field(default_factory=list)
    node_depths: dict[uuid.UUID, int] = field(default_factory=dict)
    depth_reached: int = 0
    truncated: TruncationReason | None = None


def _direction_predicate(direction: Direction) -> str:
    in_frontier = f"IN (SELECT id FROM {_FRONTIER})"
    if direction == "out":
        return f"AND cr.canonical_from_entity_id {in_frontier}"
    if direction == "in":
        return f"AND cr.canonical_to_entity_id {in_frontier}"
    return (
        f"AND (cr.canonical_from_entity_id {in_frontier} "
        f"OR cr.canonical_to_entity_id {in_frontier})"
    )


def frontier_edges(
    session: Session,
    scope: TraversalScope,
    plan: TraversalPlan,
    *,
    frontier_ids: Sequence[uuid.UUID],
    seen_edge_ids: Sequence[uuid.UUID],
    limit: int,
) -> list[CanonicalRelationshipRow]:
    """The next ``limit`` unseen visible edges touching the frontier, in a stable order.

    One statement however many entities the frontier holds. Edges are ordered by
    update time then id, the order every relationship window uses, so a truncated
    walk keeps the same edges on every run at the same data version.
    """

    active_revision_id = active_entity_graph_revision_id_for_project(
        session, project_id=scope.project_id
    )
    params: dict[str, object] = {
        "active_revision_id": active_revision_id,
        "project_id": scope.project_id,
        "tenant_id": scope.tenant_id,
        "relationship_types": list(plan.relationship_types),
        "valid_at": scope.as_of,
        "valid_from": scope.valid_from,
        "valid_to": scope.valid_to,
        "current_project_branch_id": current_project_branch_id(),
        "frontier_ids": list(dict.fromkeys(frontier_ids)),
        "seen_edge_ids": list(seen_edge_ids),
        "edge_limit": limit,
    }
    params.update(relationship_operation_params(scope.operation))
    predicates = [
        _direction_predicate(plan.direction),
        "AND NOT (cr.relationship_id = ANY(CAST(:seen_edge_ids AS uuid[])))",
    ]
    if plan.entity_types:
        params["entity_types"] = sorted(plan.entity_types)
        predicates.append(
            "AND source_entity.entity_type = ANY(CAST(:entity_types AS text[]))"
            " AND target_entity.entity_type = ANY(CAST(:entity_types AS text[]))"
        )
    rows = session.execute(
        text(
            f"""
            WITH RECURSIVE
            {effective_revision_membership_cte(include_self_overrides=True, inline=True)},
            {_FRONTIER} AS MATERIALIZED (
                SELECT DISTINCT frontier_row.id
                FROM unnest(CAST(:frontier_ids AS uuid[])) AS frontier_row(id)
            ),
            {
                entity_members_ctes(
                    ids_relation=_FRONTIER,
                    prefix="source_",
                    membership_name="effective_revision_memberships",
                )
            },
            {
                canonical_relationship_ctes_sql(
                    per_requested_entity=False,
                    operation=scope.operation,
                    candidate_endpoint=_CANDIDATE_ENDPOINT[plan.direction],
                    eligible_predicate="\n".join(predicates),
                    types=ANY_OF_TYPES,
                )
            }
            SELECT cr.relationship_id, cr.canonical_from_entity_id, cr.canonical_to_entity_id
            FROM eligible_relationships cr
            ORDER BY cr.updated_at DESC NULLS LAST, cr.relationship_id ASC
            LIMIT :edge_limit
            """
        ),
        params,
    ).mappings()
    return [
        CanonicalRelationshipRow(
            relationship_id=row["relationship_id"],
            canonical_from_entity_id=row["canonical_from_entity_id"],
            canonical_to_entity_id=row["canonical_to_entity_id"],
        )
        for row in rows
    ]


def traverse(session: Session, scope: TraversalScope, plan: TraversalPlan) -> Traversal:
    """Walk ``plan`` breadth first, one statement per depth, each edge and node once.

    ``plan.start_entity_ids`` must already be entities the caller may read. A
    node first reached at depth ``d`` is expanded at depth ``d + 1``; a node
    reached again, by a cycle or a second path, is neither expanded nor reported
    twice, but the edge that reached it is returned once. The walk stops when the
    frontier empties, ``max_depth`` hops are done, or ``max_edges`` edges are
    held. Stopping with more to read is reported, never silent: ``max_edges``
    when the cap cut a depth short, ``max_depth`` when an unreturned edge still
    leaves the last frontier.
    """

    walk = Traversal(node_depths={entity_id: 0 for entity_id in plan.start_entity_ids})
    seen_edges: set[uuid.UUID] = set()
    frontier: list[uuid.UUID] = list(walk.node_depths)
    while frontier and walk.depth_reached < plan.max_depth:
        remaining = plan.max_edges - len(walk.edges)
        rows = frontier_edges(
            session,
            scope,
            plan,
            frontier_ids=frontier,
            seen_edge_ids=list(seen_edges),
            limit=remaining + 1,
        )
        if len(rows) > remaining:
            rows = rows[:remaining]
            walk.truncated = "max_edges"
        if not rows:
            return walk
        walk.depth_reached += 1
        next_frontier: list[uuid.UUID] = []
        for row in rows:
            walk.edges.append(TraversedEdge(row=row, depth=walk.depth_reached))
            seen_edges.add(row.relationship_id)
            for endpoint_id in (row.canonical_from_entity_id, row.canonical_to_entity_id):
                if endpoint_id not in walk.node_depths:
                    walk.node_depths[endpoint_id] = walk.depth_reached
                    next_frontier.append(endpoint_id)
        if walk.truncated is not None:
            return walk
        frontier = next_frontier
    if frontier and walk.depth_reached >= plan.max_depth:
        # The last depth is done. Only an edge the walk would have returned makes
        # that a truncation; a frontier with nothing beyond it is a complete walk.
        beyond = frontier_edges(
            session,
            scope,
            plan,
            frontier_ids=frontier,
            seen_edge_ids=list(seen_edges),
            limit=1,
        )
        if beyond:
            walk.truncated = "max_depth"
    return walk


def restrict_to_visible(
    walk: Traversal, plan: TraversalPlan, visible_ids: set[uuid.UUID]
) -> Traversal:
    """The walk as it would have run had only ``visible_ids`` existed.

    The statement already applies every guard to the edges and both endpoints, so
    this removes nothing for a consistent read. It is the last check before a
    response: an entity the entity read model refuses is dropped with its edges,
    and so is everything the walk reached only through it.
    """

    if all(entity_id in visible_ids for entity_id in walk.node_depths):
        return walk
    kept = [
        edge
        for edge in walk.edges
        if edge.row.canonical_from_entity_id in visible_ids
        and edge.row.canonical_to_entity_id in visible_ids
    ]
    depths = {entity_id: 0 for entity_id in plan.start_entity_ids if entity_id in visible_ids}
    neighbours: dict[uuid.UUID, list[uuid.UUID]] = {}
    for edge in kept:
        source, target = edge.row.canonical_from_entity_id, edge.row.canonical_to_entity_id
        if plan.direction in ("out", "both"):
            neighbours.setdefault(source, []).append(target)
        if plan.direction in ("in", "both"):
            neighbours.setdefault(target, []).append(source)
    queue = deque(depths)
    while queue:
        node = queue.popleft()
        for other in neighbours.get(node, ()):
            if other not in depths:
                depths[other] = depths[node] + 1
                queue.append(other)
    restricted = Traversal(node_depths=depths, truncated=walk.truncated)
    for edge in kept:
        source, target = edge.row.canonical_from_entity_id, edge.row.canonical_to_entity_id
        origins = []
        if plan.direction in ("out", "both") and source in depths:
            origins.append(depths[source])
        if plan.direction in ("in", "both") and target in depths:
            origins.append(depths[target])
        if origins:
            restricted.edges.append(TraversedEdge(row=edge.row, depth=min(origins) + 1))
    restricted.depth_reached = max((edge.depth for edge in restricted.edges), default=0)
    return restricted


__all__ = [
    "Direction",
    "Traversal",
    "TraversalPlan",
    "TraversalScope",
    "TraversedEdge",
    "TruncationReason",
    "frontier_edges",
    "restrict_to_visible",
    "traverse",
]
