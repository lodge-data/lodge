"""Projection-backed graph window selection helpers.

Every select here runs on the caller's governed session. Row-level security on
``network_graph_projection_nodes`` and ``entities`` already removes the rows
the caller may not read, so a viewport page and its in-view count are drawn
from the same visible population. In the geographic space that agreement is
the safety property: a node's x/y there is a facility's position, and a count
that included a row the page omits would let a caller bisect a bounding box to
recover the coordinate.

A public read (a published app or an embed) also requires the ``embed``
operation, which row-level security does not decide. Public pages and counts
remove embed-refused records after selection, through ``public_embed``.
"""

from __future__ import annotations

import math
import uuid
from typing import Any, Sequence

from sqlalchemy import ColumnElement, func, or_
from sqlmodel import Session, col, select

from backend.core.network.projections.gated_counts import project_has_record_access
from backend.core.network.projections.windows.space import (
    SPACE_LNGLAT,
    SPACE_PROJECTION,
    Space,
    geo_bbox_wraps,
)
from backend.models.knowledge.entities import Entity
from backend.models.workspaces.network_graph_projections import (
    NetworkGraphProjection,
    NetworkGraphProjectionEdge,
    NetworkGraphProjectionNode,
)
from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access.public_embed import public_embed_hidden
from backend.modules.permissions.disclosure import is_public_disclosure

_RANKED_WINDOW_EDGE_SEED_NODE_FRACTION = 0.5
_RANKED_WINDOW_EDGE_SEED_MIN_NODES = 2

# Ceiling on the "of M in view" figure, in BOTH coordinate spaces.
#
# The number exists so an analyst can tell a sampled window from a complete
# one. Past this many rows it has already told them that, and the exact figure
# costs a full scan of the bounding box on every tile request -- once per pan,
# once per zoom, on a projection that can hold a million placed nodes. The
# count query stops scanning here instead.
#
# A returned count STRICTLY GREATER than this means "at least this many": the
# probe reads one row past the cap precisely so the two cases are
# distinguishable, and that is the signal the pane renders as "200,000+".
GEO_IN_BBOX_COUNT_CAP = 200_000


def _spatial_bbox_clauses(
    bbox: tuple[float, float, float, float],
    *,
    space: Space,
) -> list[ColumnElement[bool]]:
    """Bounding-box predicates for one coordinate space.

    In ``lnglat`` the x axis is longitude and wraps. A viewport straddling the
    antimeridian arrives as ``min_x > max_x`` (170 to -170), and the correct
    reading is a single OR predicate: one statement, one plan, still served by
    the partial ``(projection_id, geo_x, geo_y)`` index. Two unioned queries
    would give the wrapped case a second code path that can drift from the
    ordinary one, and there is nothing to gain from it.
    """

    min_x, min_y, max_x, max_y = bbox
    if space == SPACE_LNGLAT:
        geo_x = col(NetworkGraphProjectionNode.geo_x)
        geo_y = col(NetworkGraphProjectionNode.geo_y)
        clauses: list[ColumnElement[bool]] = [
            geo_x.is_not(None),
            geo_y >= min_y,
            geo_y <= max_y,
        ]
        if geo_bbox_wraps(bbox):
            clauses.append(or_(geo_x >= min_x, geo_x <= max_x))
        else:
            clauses.append(geo_x >= min_x)
            clauses.append(geo_x <= max_x)
        return clauses
    node_x = col(NetworkGraphProjectionNode.x)
    node_y = col(NetworkGraphProjectionNode.y)
    return [node_x >= min_x, node_x <= max_x, node_y >= min_y, node_y <= max_y]


def _spatial_rank_order(space: Space):
    """Importance ordering inside a viewport, per space.

    ``lod_rank`` is a global degree rank. In the force layout that samples a
    viewport fairly, because the layout co-locates a bbox with a community.
    Geographic density is metro-clustered instead, so a global rank returns
    the primes in a metro and hides the single-source small suppliers a
    readiness question is about; ``geo_lod_rank`` is the per-cell rank that
    round-robins the node budget across cells first.

    Ordered on the bare column, with no ``COALESCE(geo_lod_rank, lod_rank)``
    fallback for "a node placed before the geographic rank existed". There is
    no such node: ``geo_placement`` is the only writer of these columns, and
    it writes ``geo_x``/``geo_y``/``geo_lod_rank`` in one UPDATE and clears
    all three in one UPDATE. The fallback was unreachable and it cost the
    whole geographic read path -- ordering by an expression makes
    ``ix_network_graph_projection_nodes_projection_geo_rank`` ineligible, so
    every row inside a continental bbox had to be sorted before the LIMIT
    could apply.
    """

    if space == SPACE_LNGLAT:
        return (col(NetworkGraphProjectionNode.geo_lod_rank).asc(),)
    return (col(NetworkGraphProjectionNode.lod_rank).asc(),)


def _spatial_population(
    statement: Any,
    *,
    projection: NetworkGraphProjection,
    bbox: tuple[float, float, float, float],
    entity_types: set[str] | None,
    min_mention_count: int,
    property_clauses: Sequence[ColumnElement[bool]],
    space: Space,
):
    """The rows a viewport question is asked over, whatever it then asks.

    Extracted so the node select and the in-view count cannot drift into two
    slightly different populations. When they did, ``returned_nodes: 0``
    beside ``in_bbox_placed_count: 1`` told an analyst that something was in
    the box without naming it, and shrinking the box until the count flipped
    recovered its coordinate.
    """

    statement = (
        statement.join(Entity, col(Entity.id) == col(NetworkGraphProjectionNode.entity_id))
        .where(col(NetworkGraphProjectionNode.projection_id) == projection.id)
        .where(col(Entity.archived_at).is_(None))
        .where(col(Entity.mention_count) >= min_mention_count)
    )
    for clause in _spatial_bbox_clauses(bbox, space=space):
        statement = statement.where(clause)
    if entity_types:
        statement = statement.where(col(Entity.entity_type).in_(tuple(entity_types)))
    for clause in property_clauses:
        statement = statement.where(clause)
    return statement


def projected_spatial_node_rows(
    session: Session,
    *,
    projection: NetworkGraphProjection,
    bbox: tuple[float, float, float, float],
    max_nodes: int,
    entity_types: set[str] | None = None,
    min_mention_count: int = 1,
    property_clauses: Sequence[ColumnElement[bool]] = (),
    space: Space = SPACE_PROJECTION,
) -> list[NetworkGraphProjectionNode]:
    """Top ``max_nodes`` nodes by importance within a viewport bounding box.

    Drives viewport-streamed rendering of graphs too large to ship in one
    window: zoomed out the bbox spans the whole graph and this returns the
    globally most-important nodes (the overview); zoom into a region and the
    bbox shrinks so this returns that region's detail. ``bbox`` is
    ``(min_x, min_y, max_x, max_y)`` in the coordinates of ``space``:
    projection units, or degrees of longitude/latitude in ``lnglat``. The
    ``(projection_id, x, y)`` and partial ``(projection_id, geo_x, geo_y)``
    indexes make a selective bbox cheap in either space.

    It is not the geographic entry point. A viewport read in ``lnglat`` goes
    through :func:`projected_geo_node_page`, which returns the "is there more"
    answer from the same population as the page and applies the public embed
    requirement.
    """

    stmt = (
        _spatial_population(
            select(NetworkGraphProjectionNode),
            projection=projection,
            bbox=bbox,
            entity_types=entity_types,
            min_mention_count=min_mention_count,
            property_clauses=property_clauses,
            space=space,
        )
        .order_by(*_spatial_rank_order(space))
        .limit(max_nodes)
    )
    rows = session.exec(stmt).all()
    return list(rows)


def _public_embed_hidden_nodes(
    session: Session,
    projection: NetworkGraphProjection,
    entity_ids: Sequence[uuid.UUID],
) -> set[uuid.UUID]:
    """Entities among ``entity_ids`` a public read must leave out.

    Empty without asking anything outside public disclosure, and when the
    project's graph is unrestricted (no embed requirement can exist).
    """
    if not is_public_disclosure() or not entity_ids:
        return set()
    if not project_has_record_access(session, projection.project_id):
        return set()
    return public_embed_hidden(session, projection.project_id, AssetKind.ENTITY, entity_ids)


def projected_geo_node_page(
    session: Session,
    *,
    projection: NetworkGraphProjection,
    bbox: tuple[float, float, float, float],
    max_nodes: int,
    entity_types: set[str] | None = None,
    min_mention_count: int = 1,
    property_clauses: Sequence[ColumnElement[bool]] = (),
) -> tuple[list[NetworkGraphProjectionNode], bool]:
    """One viewport's worth of placed nodes, and whether the box holds more.

    Both halves of the answer come from the same population: the placed nodes
    inside ``bbox`` the caller may read. "Is there more" is not derived from
    ``projection.geo_node_count``, a project-wide total: compared with a
    box-scoped row count it would say "this box misses a placed node, counting
    the ones you may not see", which bisects to a hidden facility's position.

    The page is read one row past the budget. A public read removes
    embed-refused rows from it before the flag is taken, so the flag can only
    understate.
    """

    rows = list(
        session.exec(
            _spatial_population(
                select(NetworkGraphProjectionNode),
                projection=projection,
                bbox=bbox,
                entity_types=entity_types,
                min_mention_count=min_mention_count,
                property_clauses=property_clauses,
                space=SPACE_LNGLAT,
            )
            .order_by(*_spatial_rank_order(SPACE_LNGLAT))
            .limit(max_nodes + 1)
        ).all()
    )
    hidden = _public_embed_hidden_nodes(session, projection, [row.entity_id for row in rows])
    if hidden:
        rows = [row for row in rows if row.entity_id not in hidden]
    return rows[:max_nodes], len(rows) > max_nodes


def projected_spatial_node_count(
    session: Session,
    *,
    projection: NetworkGraphProjection,
    bbox: tuple[float, float, float, float],
    entity_types: set[str] | None = None,
    min_mention_count: int = 1,
    property_clauses: Sequence[ColumnElement[bool]] = (),
    space: Space = SPACE_PROJECTION,
) -> int:
    """How many nodes the viewport holds, ignoring the node budget, up to a cap.

    The pane reports "showing 5,000 of 41,203 in view" from this. Returning a
    budget-truncated sample with no count is the silent-wrong-map failure: an
    analyst cannot tell a region with 40 facilities from a region with 40,000
    whose tail was dropped.

    Bounded by :data:`GEO_IN_BBOX_COUNT_CAP`, which is what makes it affordable
    to ask on every tile: the inner LIMIT lets Postgres stop after the cap
    rather than counting every row a continental bbox holds. A result strictly
    above the cap means "at least the cap" and the readout renders it with a
    trailing ``+``.

    The count is taken over the rows row-level security returns, the same
    population :func:`projected_geo_node_page` pages through. A public read of
    a project with access tuples counts the capped population's identifiers
    and subtracts the embed-refused ones, so the readout agrees with the page.
    """

    population = _spatial_population(
        select(col(NetworkGraphProjectionNode.entity_id)).select_from(NetworkGraphProjectionNode),
        projection=projection,
        bbox=bbox,
        entity_types=entity_types,
        min_mention_count=min_mention_count,
        property_clauses=property_clauses,
        space=space,
    ).limit(GEO_IN_BBOX_COUNT_CAP + 1)
    if is_public_disclosure() and project_has_record_access(session, projection.project_id):
        entity_ids = list(session.exec(population).all())
        hidden = public_embed_hidden(session, projection.project_id, AssetKind.ENTITY, entity_ids)
        return len(entity_ids) - len(hidden)
    capped = population.subquery()
    return int(session.exec(select(func.count()).select_from(capped)).one())


def projected_ranked_node_rows(
    session: Session,
    *,
    projection: NetworkGraphProjection,
    max_nodes: int,
    max_edges: int,
    entity_types: set[str] | None = None,
    relationship_types: set[str] | None = None,
    min_mention_count: int = 1,
    property_clauses: Sequence[ColumnElement[bool]] = (),
) -> list[NetworkGraphProjectionNode]:
    """Choose a ranked projection window that can actually render edges.

    A pure node-rank window can return many important but disconnected nodes.
    A pure edge-seeded window can be worse on event-shaped graphs: one high-rank
    hub can fan out through thousands of fact rows and consume the viewport.
    The default ranked view therefore spends a bounded part of its node budget
    on the best projected edge endpoints, then fills the rest by node rank.
    """

    selected_ids: set[uuid.UUID] = set()
    edge_seed_node_budget = _ranked_window_edge_seed_node_budget(max_nodes)
    if max_edges > 0 and edge_seed_node_budget > 0:
        # Seed the window with the endpoints of the top edges. Select only the
        # two id columns (not full ORM edge rows) and bound the scan to what can
        # fill the seed budget -- the loop breaks once the budget is reached, so
        # the old ``max(max_edges, ...)`` over-fetched (and hydrated) tens of
        # thousands of edge objects for nothing.
        edge_stmt = (
            select(
                col(NetworkGraphProjectionEdge.from_entity_id),
                col(NetworkGraphProjectionEdge.to_entity_id),
            )
            .join(
                Entity,
                (col(Entity.id) == col(NetworkGraphProjectionEdge.from_entity_id))
                | (col(Entity.id) == col(NetworkGraphProjectionEdge.to_entity_id)),
            )
            .where(col(NetworkGraphProjectionEdge.projection_id) == projection.id)
            .where(col(Entity.archived_at).is_(None))
            .where(col(Entity.mention_count) >= min_mention_count)
            .order_by(col(NetworkGraphProjectionEdge.lod_rank).asc())
            .limit(edge_seed_node_budget * 4)
        )
        if entity_types:
            edge_stmt = edge_stmt.where(col(Entity.entity_type).in_(tuple(entity_types)))
        for clause in property_clauses:
            edge_stmt = edge_stmt.where(clause)
        if relationship_types:
            edge_stmt = edge_stmt.where(
                col(NetworkGraphProjectionEdge.relationship_type).in_(tuple(relationship_types))
            )
        edge_endpoints = session.exec(edge_stmt).all()
        for from_entity_id, to_entity_id in edge_endpoints:
            edge_node_ids = (from_entity_id, to_entity_id)
            new_ids = [entity_id for entity_id in edge_node_ids if entity_id not in selected_ids]
            if len(selected_ids) + len(new_ids) > edge_seed_node_budget:
                if len(selected_ids) >= edge_seed_node_budget:
                    break
                continue
            selected_ids.update(edge_node_ids)
            if len(selected_ids) >= edge_seed_node_budget:
                break

    remaining = max_nodes - len(selected_ids)
    if remaining > 0:
        ranked_stmt = (
            select(NetworkGraphProjectionNode)
            .join(Entity, col(Entity.id) == col(NetworkGraphProjectionNode.entity_id))
            .where(col(NetworkGraphProjectionNode.projection_id) == projection.id)
            .where(col(Entity.archived_at).is_(None))
            .where(col(Entity.mention_count) >= min_mention_count)
            .order_by(col(NetworkGraphProjectionNode.lod_rank).asc())
            .limit(max_nodes + len(selected_ids))
        )
        if entity_types:
            ranked_stmt = ranked_stmt.where(col(Entity.entity_type).in_(tuple(entity_types)))
        for clause in property_clauses:
            ranked_stmt = ranked_stmt.where(clause)
        if relationship_types:
            ranked_stmt = ranked_stmt.where(
                col(NetworkGraphProjectionNode.entity_id).in_(
                    select(col(NetworkGraphProjectionEdge.from_entity_id))
                    .where(col(NetworkGraphProjectionEdge.projection_id) == projection.id)
                    .where(
                        col(NetworkGraphProjectionEdge.relationship_type).in_(
                            tuple(relationship_types)
                        )
                    )
                    .union(
                        select(col(NetworkGraphProjectionEdge.to_entity_id))
                        .where(col(NetworkGraphProjectionEdge.projection_id) == projection.id)
                        .where(
                            col(NetworkGraphProjectionEdge.relationship_type).in_(
                                tuple(relationship_types)
                            )
                        )
                    )
                )
            )
        ranked_rows = session.exec(ranked_stmt).all()
        for row in ranked_rows:
            if row.entity_id in selected_ids:
                continue
            selected_ids.add(row.entity_id)
            remaining -= 1
            if remaining <= 0:
                break

    node_lookup = _projected_node_rows_by_entity_id(
        session,
        projection=projection,
        entity_ids=selected_ids,
        entity_types=entity_types,
        min_mention_count=min_mention_count,
        property_clauses=property_clauses,
    )
    node_rows = list(node_lookup.values())
    node_rows.sort(key=lambda row: (row.lod_rank, str(row.entity_id)))
    return node_rows[:max_nodes]


def _ranked_window_edge_seed_node_budget(max_nodes: int) -> int:
    if max_nodes <= _RANKED_WINDOW_EDGE_SEED_MIN_NODES:
        return max(0, max_nodes)
    raw_budget = math.ceil(max_nodes * _RANKED_WINDOW_EDGE_SEED_NODE_FRACTION)
    pair_aligned_budget = min(max_nodes, math.ceil(raw_budget / 2.0) * 2)
    return max(
        _RANKED_WINDOW_EDGE_SEED_MIN_NODES,
        pair_aligned_budget,
    )


def _projected_node_rows_by_entity_id(
    session: Session,
    *,
    projection: NetworkGraphProjection,
    entity_ids: set[uuid.UUID],
    entity_types: set[str] | None = None,
    min_mention_count: int = 1,
    property_clauses: Sequence[ColumnElement[bool]] = (),
) -> dict[uuid.UUID, NetworkGraphProjectionNode]:
    if not entity_ids:
        return {}
    stmt = (
        select(NetworkGraphProjectionNode)
        .join(Entity, col(Entity.id) == col(NetworkGraphProjectionNode.entity_id))
        .where(col(NetworkGraphProjectionNode.projection_id) == projection.id)
        .where(col(NetworkGraphProjectionNode.entity_id).in_(tuple(entity_ids)))
        .where(col(Entity.archived_at).is_(None))
        .where(col(Entity.mention_count) >= min_mention_count)
    )
    if entity_types:
        stmt = stmt.where(col(Entity.entity_type).in_(tuple(entity_types)))
    for clause in property_clauses:
        stmt = stmt.where(clause)
    rows = session.exec(stmt).all()
    return {row.entity_id: row for row in rows}
