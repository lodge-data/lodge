"""Candidate-scoped graph loading for agent search.

The prototype loaded edges for the whole project; here the graph is scoped
to the candidate frontier: each seed's strongest 1-hop edges, then the edges
among the assets the engine keeps (the 2-hop boost in ranking.graph_boosts
needs neighbor-of-neighbor edges). Only key columns are read. Edge sources:

- ``asset_edges`` lineage/citations (weights by edge type, as benchmarked),
- report ``asset_refs`` (reports cite the assets they embed),
- ``entity_relationships`` (entity<->entity),
- ``EntityDocumentContribution`` (entity<->document co-mention),

the last two being the thesis's entity-graph expansion the prototype
lacked. The graph is undirected with max-weight edge merging.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from typing import Any, Iterable, Mapping, Sequence

import sqlalchemy as sa
from sqlmodel import Session, col

from backend.core.ontology.branch_scope import branch_scope_clause
from backend.models.assets.edges import AssetEdge
from backend.models.documents.reports import Report
from backend.models.knowledge.entities import EntityRelationship
from backend.models.knowledge.entity_document_contributions import EntityDocumentContribution
from backend.modules.assets import AssetKind
from backend.modules.search.agent_search.ranking import AssetKey

_ENTITY_EDGE_WEIGHT = 0.5
_REPORT_REF_WEIGHT = 0.55


#: Edges one seed may contribute per edge source and per direction, strongest
#: first, so a hub (a table materialised into thousands of entities) cannot
#: pull its whole neighbourhood into one search.
MAX_EDGES_PER_SEED = 50

Edge = tuple[AssetKey, AssetKey, float]


def load_candidate_graph(
    session: Session,
    project_id: uuid.UUID,
    seed_keys: set[AssetKey],
    *,
    tenant_id: uuid.UUID | None = None,
) -> tuple[dict[AssetKey, dict[AssetKey, float]], set[AssetKey]]:
    """Adjacency between the seeds and their strongest 1-hop neighbours.

    Returns ``(graph, neighbor_keys)`` where ``neighbor_keys`` are nodes
    discovered through edges that were not in ``seed_keys`` — the engine
    hydrates these as graph-expansion candidates (hydration drops any that
    live outside the project, so cross-project edges cannot leak results).
    ``tenant_id`` additionally scopes the asset_edges query so the graph
    layer is fail-closed on its own, not only via hydration. Once the engine
    has chosen which neighbours to keep, ``add_edges_within`` adds the edges
    among them that the 2-hop boost and centrality use.
    """
    graph: dict[AssetKey, dict[AssetKey, float]] = {key: {} for key in seed_keys}
    if not seed_keys:
        return graph, set()
    for left, right, weight in _seed_edges(session, project_id, seed_keys, tenant_id=tenant_id):
        _add(graph, left, right, weight)
    return graph, set(graph) - set(seed_keys)


def add_edges_within(
    session: Session,
    project_id: uuid.UUID,
    graph: dict[AssetKey, dict[AssetKey, float]],
    keys: set[AssetKey],
    *,
    tenant_id: uuid.UUID | None = None,
) -> None:
    """Add every edge whose two ends are both in ``keys``.

    Ranking only ever reads edges between assets it hydrated, so this is the
    whole neighbour-of-neighbour adjacency it needs, bounded by ``keys``.
    """
    for left, right, weight in _edges_within(session, project_id, keys, tenant_id=tenant_id):
        if left in keys and right in keys:
            _add(graph, left, right, weight)


def _edge_weight_sql() -> sa.Case[float]:
    edge_type = col(AssetEdge.edge_type)
    return sa.case(
        (edge_type.in_(_STRONG_EDGE_TYPES), 0.8),
        (edge_type.in_(_CITATION_EDGE_TYPES), 0.65),
        else_=0.5,
    )


def _strongest_per_seed(
    columns: Sequence[sa.Label[Any]],
    seed_column: Any,
    order_by: Sequence[Any],
    filters: Sequence[Any],
) -> sa.Select[Any]:
    """``columns`` for at most MAX_EDGES_PER_SEED rows per ``seed_column`` value."""
    rank = sa.func.row_number().over(partition_by=seed_column, order_by=order_by)
    ranked = sa.select(*columns, rank.label("seed_rank")).where(*filters).subquery()
    return sa.select(*(ranked.c[column.name] for column in columns)).where(
        ranked.c.seed_rank <= MAX_EDGES_PER_SEED
    )


def _asset_edge_columns() -> list[sa.Label[Any]]:
    return [
        col(AssetEdge.upstream_kind).label("left_kind"),
        col(AssetEdge.upstream_id).label("left_id"),
        col(AssetEdge.downstream_kind).label("right_kind"),
        col(AssetEdge.downstream_id).label("right_id"),
        _edge_weight_sql().label("weight"),
    ]


def _relationship_columns() -> list[sa.Label[Any]]:
    return [
        col(EntityRelationship.from_entity_id).label("left_id"),
        col(EntityRelationship.to_entity_id).label("right_id"),
    ]


def _contribution_columns() -> list[sa.Label[Any]]:
    return [
        col(EntityDocumentContribution.entity_id).label("left_id"),
        col(EntityDocumentContribution.document_id).label("right_id"),
    ]


def _asset_edge_tenant_filter(tenant_id: uuid.UUID | None) -> list[sa.ColumnElement[bool]]:
    if tenant_id is None:
        return []
    # Exclude edges positively stamped with another tenant. Rows with a NULL
    # tenant (pre-envelope legacy emitters, ~40% of production edges) stay in:
    # asset ids are globally unique UUIDs and project hydration remains the
    # result boundary for them.
    return [sa.or_(col(AssetEdge.tenant_id) == tenant_id, col(AssetEdge.tenant_id).is_(None))]


def _endpoint_in(kind_column: Any, id_column: Any, keys: set[AssetKey]) -> sa.ColumnElement[bool]:
    """Match an edge endpoint by (kind, id), the shape its indexes lead with.

    asset_edges holds millions of rows; filtering on the id alone cannot use
    the (kind, id) endpoint indexes and scans every edge of the tenant.
    """
    ids_by_kind: dict[str, set[uuid.UUID]] = defaultdict(set)
    for kind, asset_id in keys:
        ids_by_kind[kind].add(asset_id)
    return sa.or_(
        *(
            sa.and_(kind_column == kind, id_column.in_(ids))
            for kind, ids in sorted(ids_by_kind.items())
        )
    )


def _asset_edges(rows: Iterable[sa.Row[Any]]) -> list[Edge]:
    return [
        (
            (str(row.left_kind), row.left_id),
            (str(row.right_kind), row.right_id),
            float(row.weight),
        )
        for row in rows
    ]


def _entity_pairs(rows: Iterable[sa.Row[Any]], right_kind: str) -> list[Edge]:
    return [
        ((AssetKind.ENTITY.value, row.left_id), (right_kind, row.right_id), _ENTITY_EDGE_WEIGHT)
        for row in rows
    ]


def _report_ref_edges(
    session: Session,
    project_id: uuid.UUID,
    report_ids: set[uuid.UUID],
    *,
    limit: int | None,
) -> list[Edge]:
    edges: list[Edge] = []
    if not report_ids:
        return edges
    for report_id, asset_refs in session.execute(
        sa.select(col(Report.id), col(Report.asset_refs)).where(
            col(Report.project_id) == project_id, col(Report.id).in_(report_ids)
        )
    ).all():
        refs = asset_refs or []
        for raw_ref in refs if limit is None else refs[:limit]:
            try:
                ref = (str(raw_ref["kind"]), uuid.UUID(str(raw_ref["id"])))
            except (KeyError, TypeError, ValueError):
                continue
            edges.append((("report", report_id), ref, _REPORT_REF_WEIGHT))
    return edges


def _ids_of(keys: set[AssetKey], kind: str) -> set[uuid.UUID]:
    return {asset_id for key_kind, asset_id in keys if key_kind == kind}


def _seed_edges(
    session: Session,
    project_id: uuid.UUID,
    seeds: set[AssetKey],
    *,
    tenant_id: uuid.UUID | None,
) -> list[Edge]:
    entity_ids = _ids_of(seeds, AssetKind.ENTITY.value)
    document_ids = _ids_of(seeds, AssetKind.DOCUMENT.value)
    edges: list[Edge] = []

    edge_columns = _asset_edge_columns()
    edge_order = [_edge_weight_sql().desc(), col(AssetEdge.id)]
    for kind_column, id_column in (
        (col(AssetEdge.upstream_kind), col(AssetEdge.upstream_id)),
        (col(AssetEdge.downstream_kind), col(AssetEdge.downstream_id)),
    ):
        stmt = _strongest_per_seed(
            edge_columns,
            id_column,
            edge_order,
            [_endpoint_in(kind_column, id_column, seeds), *_asset_edge_tenant_filter(tenant_id)],
        )
        edges.extend(_asset_edges(session.execute(stmt)))

    edges.extend(
        _report_ref_edges(
            session,
            project_id,
            _ids_of(seeds, "report"),
            limit=MAX_EDGES_PER_SEED,
        )
    )

    if entity_ids:
        for seed_column in (
            col(EntityRelationship.from_entity_id),
            col(EntityRelationship.to_entity_id),
        ):
            stmt = _strongest_per_seed(
                _relationship_columns(),
                seed_column,
                [col(EntityRelationship.id)],
                [
                    col(EntityRelationship.project_id) == project_id,
                    seed_column.in_(entity_ids),
                    # Live agent search never expands the graph through
                    # managed-pipeline test-run sandbox edges; an in-scope
                    # search still sees its own rows.
                    branch_scope_clause(EntityRelationship),
                ],
            )
            edges.extend(_entity_pairs(session.execute(stmt), AssetKind.ENTITY.value))

    seed_sides: tuple[tuple[Any, set[uuid.UUID]], ...] = (
        (col(EntityDocumentContribution.entity_id), entity_ids),
        (col(EntityDocumentContribution.document_id), document_ids),
    )
    for seed_column, seed_ids in seed_sides:
        if not seed_ids:
            continue
        stmt = _strongest_per_seed(
            _contribution_columns(),
            seed_column,
            [col(EntityDocumentContribution.id)],
            [
                col(EntityDocumentContribution.project_id) == project_id,
                col(EntityDocumentContribution.entity_id).is_not(None),
                seed_column.in_(seed_ids),
            ],
        )
        edges.extend(_entity_pairs(session.execute(stmt), AssetKind.DOCUMENT.value))
    return edges


def _edges_within(
    session: Session,
    project_id: uuid.UUID,
    keys: set[AssetKey],
    *,
    tenant_id: uuid.UUID | None,
) -> list[Edge]:
    if not keys:
        return []
    entity_ids = _ids_of(keys, AssetKind.ENTITY.value)
    document_ids = _ids_of(keys, AssetKind.DOCUMENT.value)
    edges = _asset_edges(
        session.execute(
            sa.select(*_asset_edge_columns()).where(
                _endpoint_in(col(AssetEdge.upstream_kind), col(AssetEdge.upstream_id), keys),
                _endpoint_in(col(AssetEdge.downstream_kind), col(AssetEdge.downstream_id), keys),
                *_asset_edge_tenant_filter(tenant_id),
            )
        )
    )
    edges.extend(_report_ref_edges(session, project_id, _ids_of(keys, "report"), limit=None))
    if entity_ids:
        edges.extend(
            _entity_pairs(
                session.execute(
                    sa.select(*_relationship_columns()).where(
                        col(EntityRelationship.project_id) == project_id,
                        col(EntityRelationship.from_entity_id).in_(entity_ids),
                        col(EntityRelationship.to_entity_id).in_(entity_ids),
                        branch_scope_clause(EntityRelationship),
                    )
                ),
                AssetKind.ENTITY.value,
            )
        )
    if entity_ids and document_ids:
        edges.extend(
            _entity_pairs(
                session.execute(
                    sa.select(*_contribution_columns()).where(
                        col(EntityDocumentContribution.project_id) == project_id,
                        col(EntityDocumentContribution.entity_id).in_(entity_ids),
                        col(EntityDocumentContribution.document_id).in_(document_ids),
                    )
                ),
                AssetKind.DOCUMENT.value,
            )
        )
    return edges


def _add(
    graph: dict[AssetKey, dict[AssetKey, float]],
    left: AssetKey,
    right: AssetKey,
    weight: float,
) -> None:
    if left == right:
        return
    graph.setdefault(left, {})
    graph.setdefault(right, {})
    graph[left][right] = max(graph[left].get(right, 0.0), weight)
    graph[right][left] = max(graph[right].get(left, 0.0), weight)


_STRONG_EDGE_TYPES = ("materializes", "derived_from", "uses", "references")
_CITATION_EDGE_TYPES = ("cites", "quotes_from")


def adjacent_asset_payload(
    key: AssetKey,
    graph: Mapping[AssetKey, Mapping[AssetKey, float]],
    names: Mapping[AssetKey, str],
) -> tuple[dict[str, str], ...]:
    neighbors = sorted(graph.get(key, {}).items(), key=lambda item: item[1], reverse=True)
    payload: list[dict[str, str]] = []
    for neighbor, _ in neighbors[:5]:
        name = names.get(neighbor)
        if name is None:
            continue
        payload.append({"kind": neighbor[0], "asset_id": str(neighbor[1]), "name": name})
    return tuple(payload)
