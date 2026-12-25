"""Graph analytics over a caller's visible, countable projection."""

from __future__ import annotations

import uuid
from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from functools import wraps
from typing import Any

from sqlmodel import Session

from backend.core.network.projections.contracts import ProjectedGraphWindow
from backend.models.workspaces.network_graph_projections import NetworkGraphProjection
from backend.modules.permissions.data_access.rules import AccessOperation


@dataclass(frozen=True)
class ViewerAnalysis:
    metrics: Mapping[str, dict[str, Any]]
    in_degree: Mapping[str, int]
    out_degree: Mapping[str, int]
    summary: dict[str, Any] | None = None
    request_id: uuid.UUID | None = None

    @property
    def communities(self) -> list[dict[str, int]]:
        if self.summary is not None:
            return self.summary.get("community_sizes", [])
        if hasattr(self.metrics, "community_counts"):
            return self.metrics.community_counts()
        counts = Counter(int(row["community"]) for row in self.metrics.values())
        return [
            {"id": key, "size": size}
            for key, size in sorted(counts.items(), key=lambda pair: (-pair[1], pair[0]))
        ]


def analyze_visible_graph(
    nodes: Iterable[Any], edges: Iterable[tuple[Any, Any]], *, include_centralities: bool = True
) -> ViewerAnalysis:
    """Compute admitted topology with compact sparse arrays and bounded compute phases."""
    from backend.core.network.projections.sparse_analysis import analyze_sparse_graph

    return analyze_sparse_graph(nodes, edges, include_centralities=include_centralities)


def projection_viewer_analysis(
    session: Session,
    projection: NetworkGraphProjection,
    operation: AccessOperation = "aggregate",
    *,
    include_centralities: bool = True,
    progress: Callable[[str, int, int], None] | None = None,
) -> ViewerAnalysis:
    """Stream the visible, countable topology into one compact sparse graph."""
    from backend.core.network.projections.viewer_topology import viewer_topology
    from backend.modules.permissions.data_access.record_admission import assert_governed

    assert_governed(session)
    nodes, edges = viewer_topology(session, projection, operation, include_types=True)
    try:
        from backend.core.network.projections.sparse_analysis import analyze_sparse_graph

        node_types: Counter[str] = Counter()
        edge_types: Counter[str] = Counter()

        def node_ids():
            for processed, (entity_id, entity_type) in enumerate(nodes, 1):
                if progress is not None and processed % 5_000 == 0:
                    progress("graph_nodes", processed, 0)
                node_types[str(entity_type or "unknown")] += 1
                yield entity_id

        def edge_pairs():
            for source, target, relationship_type in edges:
                edge_types[str(relationship_type or "unknown")] += 1
                yield source, target

        analysis = analyze_sparse_graph(
            node_ids(), edge_pairs(), include_centralities=include_centralities, progress=progress
        )
        communities = analysis.communities
        return ViewerAnalysis(
            analysis.metrics,
            analysis.in_degree,
            analysis.out_degree,
            summary={
                "entities": len(analysis.metrics),
                "relationships": sum(edge_types.values()),
                "communities_total": len(communities),
                "community_sizes": communities,
                "type_counts": dict(node_types),
                "relationship_type_counts": dict(edge_types),
            },
        )
    finally:
        nodes.close()
        edges.close()


def with_viewer_window_metrics(
    loader: Callable[..., ProjectedGraphWindow],
) -> Callable[..., ProjectedGraphWindow]:
    """Fill a display window with the full caller-admitted projection metrics."""

    @wraps(loader)
    def load(
        session: Session, *, projection: NetworkGraphProjection, **kwargs: Any
    ) -> ProjectedGraphWindow:
        from backend.core.network.projections.gated_counts import project_has_record_access

        window: ProjectedGraphWindow = loader(session, projection=projection, **kwargs)
        if not window.nodes or not project_has_record_access(session, projection.project_id):
            return window
        from fastapi import HTTPException

        from backend.core.network.projections.viewer_analysis_authority import read_analysis
        from backend.core.network.projections.viewer_requests import request_viewer_analysis

        compact = isinstance(window.nodes[0], list)
        # A display window does not define a new analytics population. Use the
        # complete admitted projection, as persisted metrics do for open graphs.
        batch_size = 5_000
        first_ids = [
            uuid.UUID(str(node[0] if compact else node["id"])) for node in window.nodes[:batch_size]
        ]
        analysis = request_viewer_analysis(session, projection, entity_ids=first_ids)
        communities = {}
        unavailable = {key: None for key in ("degree", "pagerank", "betweenness", "community")}
        for offset in range(0, len(window.nodes), batch_size):
            batch = window.nodes[offset : offset + batch_size]
            metrics = analysis.metrics
            if offset and analysis.request_id is not None:
                result = read_analysis(
                    session,
                    analysis.request_id,
                    [uuid.UUID(str(node[0] if compact else node["id"])) for node in batch],
                )
                if result is None:
                    raise HTTPException(
                        status_code=409, detail="Network analysis changed; refresh this view"
                    )
                metrics = {
                    row["entity_id"]: {
                        key: row[key] for key in ("degree", "pagerank", "betweenness", "community")
                    }
                    for row in result["metrics"]
                }
            for node in batch:
                identifier = str(node[0] if compact else node["id"])
                values = metrics.get(identifier, unavailable)
                communities[identifier] = values["community"]
                if compact:
                    node[5:9] = [
                        values[key] for key in ("degree", "pagerank", "betweenness", "community")
                    ]
                else:
                    node["metrics"] = values
        for edge in window.edges:
            source = edge[1] if compact else edge["source"]
            target = edge[2] if compact else edge["target"]
            source_group = communities.get(str(source))
            target_group = communities.get(str(target))
            same_group = source_group is not None and source_group == target_group
            if compact:
                edge[5:8] = [source_group, target_group, same_group]
            else:
                edge.update(
                    source_community=source_group,
                    target_community=target_group,
                    intra_community=same_group,
                )
        return window

    return load
