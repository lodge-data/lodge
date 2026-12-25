"""Asset-level lineage graph traversal."""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import aliased
from sqlmodel import col, select

from backend.api.asset_lineage.graph_types import (
    AssetLevelLineageEdge,
    AssetLevelLineageResult,
)
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.core.ontology.branch_visibility_arms import main_arm_clauses
from backend.models.assets.edges import AssetEdge
from backend.modules.assets import AssetKind
from backend.modules.lineage import LineageDirection, LineageNode
from backend.modules.lineage.service.traversal import _tenant_filter as tenant_filter


def edge_tenant_match(tenant_id: uuid.UUID | None) -> Any:
    """The tenant condition on one owner arm of Main's edges."""

    tenant = col(AssetEdge.tenant_id)
    return tenant.is_(None) if tenant_id is None else tenant == tenant_id


def policy_taint_flag(edge_metadata: Any) -> Any:
    """True for an edge whose provenance envelope carries a policy taint."""

    return edge_metadata["provenance_envelope"].op("?")("policy_taint")


def grouped_edge_aggregates(
    *, edge_id: Any, locator: Any, downstream_locator: Any, policy_taint: Any
) -> list[Any]:
    """What every grouped lineage link reports about the edges it groups.

    The sample prefers an edge carrying a policy taint, so a drill-down opens
    the evidence that governs the link.
    """

    id_as_text = sa.cast(edge_id, sa.String)
    return [
        sa.func.count().label("edge_count"),
        sa.func.bool_or(sa.or_(locator.is_not(None), downstream_locator.is_not(None))).label(
            "has_locator_provenance"
        ),
        sa.func.coalesce(
            sa.func.min(sa.case((policy_taint, id_as_text), else_=None)),
            sa.func.min(id_as_text),
        ).label("granular_edge_sample_id"),
    ]


def _lineage_edges(tenant_id: uuid.UUID | None) -> tuple[Any, Callable[[Any], Any]]:
    """The tenant's visible edges to group, and the scoping each grouped read needs.

    On Main they are one ``UNION ALL`` arm per owner (base, and each merged
    member): the frontier's conditions reach every arm, so each seeks its own
    label in the endpoint indexes. Under the Main ``OR`` the label is no index
    condition and the read walks every branch's edges of the frontier.
    """

    if current_project_branch_id() is not None:
        return AssetEdge, lambda stmt: tenant_filter(stmt, tenant_id)
    tenant_match = edge_tenant_match(tenant_id)
    arms = [select(AssetEdge).where(tenant_match, arm) for arm in main_arm_clauses(AssetEdge)]
    edge = aliased(AssetEdge, sa.union_all(*arms).subquery("asset_edges"))
    return edge, lambda stmt: stmt.execution_options(include_all_project_branches=True)


def asset_level_edges_for_frontier(
    session,
    *,
    frontier: set[tuple[AssetKind, uuid.UUID]],
    direction: LineageDirection,
    tenant_id: uuid.UUID | None,
    limit: int | None = None,
    canonical_entity_id: uuid.UUID | None = None,
    equivalent_entity_ids: set[uuid.UUID] | None = None,
    neighbor_refs: set[tuple[AssetKind, uuid.UUID]] | None = None,
    excluded_edges: set[tuple[AssetKind, uuid.UUID, AssetKind, uuid.UUID, str]] | None = None,
) -> list[AssetLevelLineageEdge]:
    """Return one grouped lineage edge per asset-pair/type for one frontier."""

    if not frontier:
        return []

    edge_row, scoped = _lineage_edges(tenant_id)
    frontier_values = sorted((kind.value, asset_id) for kind, asset_id in frontier)
    if direction is LineageDirection.UPSTREAM:
        endpoint_filter = sa.tuple_(
            col(edge_row.downstream_kind),
            col(edge_row.downstream_id),
        ).in_(frontier_values)
    else:
        endpoint_filter = sa.tuple_(
            col(edge_row.upstream_kind),
            col(edge_row.upstream_id),
        ).in_(frontier_values)

    upstream_id_col: Any = col(edge_row.upstream_id)
    downstream_id_col: Any = col(edge_row.downstream_id)
    normalized_entity_ids = set(equivalent_entity_ids or ())
    if canonical_entity_id is not None and normalized_entity_ids:
        upstream_id_col = sa.case(
            (
                sa.and_(
                    col(edge_row.upstream_kind) == AssetKind.ENTITY.value,
                    col(edge_row.upstream_id).in_(normalized_entity_ids),
                ),
                canonical_entity_id,
            ),
            else_=col(edge_row.upstream_id),
        ).label("upstream_id")
        downstream_id_col = sa.case(
            (
                sa.and_(
                    col(edge_row.downstream_kind) == AssetKind.ENTITY.value,
                    col(edge_row.downstream_id).in_(normalized_entity_ids),
                ),
                canonical_entity_id,
            ),
            else_=col(edge_row.downstream_id),
        ).label("downstream_id")

    group_cols = [
        col(edge_row.upstream_kind),
        upstream_id_col,
        col(edge_row.downstream_kind),
        downstream_id_col,
        col(edge_row.edge_type),
    ]
    neighbor_kind_col = (
        col(edge_row.upstream_kind)
        if direction is LineageDirection.UPSTREAM
        else col(edge_row.downstream_kind)
    )
    neighbor_id_col = (
        upstream_id_col if direction is LineageDirection.UPSTREAM else downstream_id_col
    )
    stmt = select(  # type: ignore[call-overload]
        *group_cols,
        *grouped_edge_aggregates(
            edge_id=col(edge_row.id),
            locator=col(edge_row.locator),
            downstream_locator=col(edge_row.downstream_locator),
            policy_taint=policy_taint_flag(col(edge_row.edge_metadata)),
        ),
    )
    # Canonical component members can normalize to an entity self-link. The
    # graph discards those links, so they must not consume a grouped SQL slot.
    entity_self_group = sa.and_(
        col(edge_row.upstream_kind) == AssetKind.ENTITY.value,
        col(edge_row.downstream_kind) == AssetKind.ENTITY.value,
        upstream_id_col == downstream_id_col,
    )
    stmt = scoped(stmt.where(endpoint_filter, sa.not_(entity_self_group)))
    if neighbor_refs is not None:
        stmt = stmt.where(
            sa.tuple_(neighbor_kind_col, neighbor_id_col).in_(
                sorted((kind.value, id_) for kind, id_ in neighbor_refs)
            )
        )
    if excluded_edges:
        stmt = stmt.where(
            sa.tuple_(*group_cols).not_in(
                sorted(
                    (up.value, up_id, down.value, down_id, type_)
                    for up, up_id, down, down_id, type_ in excluded_edges
                )
            )
        )

    # Keep entity fanout behind every other asset kind without sorting the
    # entire matching edge set. A materialized table can have hundreds of
    # thousands of entity children; ORDER BY CASE forced PostgreSQL to group
    # and sort all of them before applying a small graph limit. The three
    # neighbor-kind ranges preserve the existing non-entity-first contract
    # while allowing endpoint indexes to stop as soon as the requested page is
    # full.
    rows: list[sa.Row] = []
    entity_kind = AssetKind.ENTITY.value
    neighbor_ranges = (
        (sa.true(),)
        if neighbor_refs is not None
        else (
            neighbor_kind_col < entity_kind,
            neighbor_kind_col > entity_kind,
            neighbor_kind_col == entity_kind,
        )
    )
    for neighbor_range in neighbor_ranges:
        remaining = None if limit is None else limit - len(rows)
        if remaining is not None and remaining <= 0:
            break
        range_stmt = (
            stmt.where(neighbor_range)
            .group_by(*group_cols)
            .order_by(neighbor_kind_col, neighbor_id_col, col(edge_row.edge_type))
        )
        if remaining is not None:
            range_stmt = range_stmt.limit(remaining)
        rows.extend(session.execute(range_stmt).all())

    edges: list[AssetLevelLineageEdge] = []
    for row in rows:
        try:
            upstream_kind = AssetKind(row.upstream_kind)
            downstream_kind = AssetKind(row.downstream_kind)
        except ValueError:
            continue
        sample_id = uuid.UUID(str(row.granular_edge_sample_id))
        edges.append(
            AssetLevelLineageEdge(
                id=sample_id,
                upstream_kind=upstream_kind,
                upstream_id=row.upstream_id,
                downstream_kind=downstream_kind,
                downstream_id=row.downstream_id,
                edge_type=row.edge_type,
                edge_count=int(row.edge_count),
                has_locator_provenance=bool(row.has_locator_provenance),
                granular_edge_sample_id=sample_id,
            )
        )
    if direction is LineageDirection.DOWNSTREAM:
        edges.sort(
            key=lambda edge: (
                1 if edge.downstream_kind is AssetKind.ENTITY else 0,
                edge.upstream_kind.value,
                str(edge.upstream_id),
                edge.downstream_kind.value,
                str(edge.downstream_id),
                edge.edge_type,
            )
        )
        if limit is not None:
            edges = edges[:limit]
    return edges


def walk_asset_level_lineage(
    session,
    *,
    asset_kind: AssetKind,
    asset_id: uuid.UUID,
    direction: LineageDirection,
    depth: int,
    tenant_id: uuid.UUID | None,
    max_nodes: int | None,
    max_edges: int | None,
    max_ms: int,
    equivalent_entity_ids: set[uuid.UUID] | None = None,
) -> AssetLevelLineageResult:
    started = time.monotonic()
    origin = LineageNode(kind=asset_kind, id=asset_id, depth=0)

    def elapsed() -> int:
        return int((time.monotonic() - started) * 1000)

    if depth <= 0:
        return AssetLevelLineageResult(
            origin=origin,
            nodes=[origin],
            edges=[],
            elapsed_ms=elapsed(),
        )

    nodes = [origin]
    edges: list[AssetLevelLineageEdge] = []
    origin_entity_ids = (
        set(equivalent_entity_ids or ()) | {asset_id}
        if asset_kind is AssetKind.ENTITY
        else {asset_id}
    )
    visited: set[tuple[AssetKind, uuid.UUID]] = {
        (asset_kind, entity_id) for entity_id in origin_entity_ids
    }
    seen_edges: set[tuple[AssetKind, uuid.UUID, AssetKind, uuid.UUID, str]] = set()
    node_limit_reached = False
    edge_limit_reached = False
    time_limit_reached = False
    directions_to_explore = (
        [LineageDirection.UPSTREAM, LineageDirection.DOWNSTREAM]
        if direction is LineageDirection.BOTH
        else [direction]
    )
    frontiers = {
        d: {(asset_kind, entity_id) for entity_id in origin_entity_ids}
        for d in directions_to_explore
    }

    for current_depth in range(depth):
        for dir_ in directions_to_explore:
            frontier = frontiers[dir_]
            if not frontier:
                continue
            # Limits describe work withheld, not an already completed direction.
            if elapsed() >= max_ms:
                time_limit_reached = True
                break
            remaining_edges = None if max_edges is None else max_edges - len(edges)
            if remaining_edges is not None and remaining_edges <= 0:
                edge_limit_reached = True
                break
            hop_edges = asset_level_edges_for_frontier(
                session,
                frontier=frontier,
                direction=dir_,
                tenant_id=tenant_id,
                limit=remaining_edges + 1 if remaining_edges is not None else None,
                canonical_entity_id=asset_id if current_depth == 0 else None,
                equivalent_entity_ids=origin_entity_ids if current_depth == 0 else None,
            )
            if remaining_edges is not None and len(hop_edges) > remaining_edges:
                edge_limit_reached = True
                hop_edges = hop_edges[:remaining_edges]
            next_frontier: set[tuple[AssetKind, uuid.UUID]] = set()
            for edge in hop_edges:
                if (
                    edge.upstream_kind is AssetKind.ENTITY
                    and edge.downstream_kind is AssetKind.ENTITY
                    and edge.upstream_id == edge.downstream_id
                ):
                    continue
                next_kind = (
                    edge.upstream_kind
                    if dir_ is LineageDirection.UPSTREAM
                    else edge.downstream_kind
                )
                next_id = (
                    edge.upstream_id if dir_ is LineageDirection.UPSTREAM else edge.downstream_id
                )
                node_key = (next_kind, next_id)
                is_new_node = node_key not in visited
                if is_new_node and max_nodes is not None and len(nodes) >= max_nodes:
                    node_limit_reached = True
                    continue

                edge_key = (
                    edge.upstream_kind,
                    edge.upstream_id,
                    edge.downstream_kind,
                    edge.downstream_id,
                    edge.edge_type,
                )
                if edge_key not in seen_edges:
                    seen_edges.add(edge_key)
                    edges.append(edge)

                if is_new_node:
                    visited.add(node_key)
                    nodes.append(LineageNode(kind=next_kind, id=next_id, depth=current_depth + 1))
                    next_frontier.add(node_key)
            frontiers[dir_] = next_frontier
        if edge_limit_reached or time_limit_reached:
            break

    # Discovery's time budget must not turn an already selected source chain
    # into unrelated peers. Complete only recorded links between selected
    # assets, from endpoints still inside the requested depth. This bounded
    # grouped read adds no nodes and shares the response's edge cap. As with a
    # frontier SQL read, it finishes before returning; elapsed time includes it
    # and the original partial-discovery flag remains set.
    if time_limit_reached and len(nodes) > 1:
        interior = {(node.kind, node.id) for node in nodes if node.depth < depth}
        if (asset_kind, asset_id) in interior:
            interior.update((asset_kind, id_) for id_ in origin_entity_ids)
        for dir_ in directions_to_explore:
            remaining = None if max_edges is None else max_edges - len(edges)
            if remaining is not None and remaining <= 0:
                break
            links = asset_level_edges_for_frontier(
                session,
                frontier=interior,
                direction=dir_,
                tenant_id=tenant_id,
                neighbor_refs=visited,
                excluded_edges=seen_edges,
                limit=remaining + 1 if remaining is not None else None,
                canonical_entity_id=asset_id,
                equivalent_entity_ids=origin_entity_ids,
            )
            if remaining is not None and len(links) > remaining:
                edge_limit_reached = True
                links = links[:remaining]
            for edge in links:
                key = (
                    edge.upstream_kind,
                    edge.upstream_id,
                    edge.downstream_kind,
                    edge.downstream_id,
                    edge.edge_type,
                )
                if (
                    edge.upstream_kind is AssetKind.ENTITY
                    and edge.downstream_kind is AssetKind.ENTITY
                    and edge.upstream_id == edge.downstream_id
                ):
                    continue
                if key not in seen_edges:
                    seen_edges.add(key)
                    edges.append(edge)

    return AssetLevelLineageResult(
        origin=origin,
        nodes=nodes,
        edges=edges,
        node_limit_reached=node_limit_reached,
        edge_limit_reached=edge_limit_reached,
        time_limit_reached=time_limit_reached,
        elapsed_ms=elapsed(),
    )
