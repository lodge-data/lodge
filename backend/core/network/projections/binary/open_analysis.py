"""Analytics for the open population packed into a shared artifact."""

from types import SimpleNamespace
from typing import Any

from sqlalchemy import text

from backend.core.network.projections.binary.build_control import checkpoint
from backend.core.network.projections.binary.exclusion import (
    artifact_source_identity,
    projection_artifact_exclusion,
)
from backend.core.network.projections.binary.queries import (
    open_entity_predicate,
    open_relationship_predicate,
)
from backend.core.network.projections.sparse_analysis import analyze_sparse_graph
from backend.core.network.projections.viewer_analysis import ViewerAnalysis


def open_projection_analysis(session, projection) -> ViewerAnalysis | None:
    exclusion = projection_artifact_exclusion(session, projection=projection)
    if not exclusion.token:
        return None
    identity = artifact_source_identity(exclusion.token)
    key = (projection.id, projection.graph_signature, identity)
    memo = session.info.setdefault("_network_open_analytics", {})
    if key in memo:
        return memo[key]
    nodes = (
        session.execute(
            text(
                "SELECT n.entity_id FROM network_graph_projection_nodes n "
                "JOIN entities e ON e.id=n.entity_id WHERE n.projection_id=:projection_id "
                "AND e.archived_at IS NULL" + open_entity_predicate("e")
            ),
            {"projection_id": projection.id},
            execution_options={"stream_results": True, "yield_per": 5000},
        )
        .scalars()
        .yield_per(5000)
    )
    edges = session.execute(
        text(
            "SELECT edge.from_entity_id,edge.to_entity_id FROM network_graph_projection_edges edge "
            "WHERE edge.projection_id=:projection_id " + open_relationship_predicate("edge")
        ),
        {"projection_id": projection.id},
        execution_options={"stream_results": True, "yield_per": 5000},
    ).yield_per(5000)
    try:
        analysis = analyze_sparse_graph(
            nodes,
            edges,
            include_centralities=True,
            progress=lambda phase, done, total: checkpoint(phase, done, total, force_cancel=True),
        )
    finally:
        nodes.close()
        edges.close()
    memo[key] = analysis
    return analysis


def with_open_metrics(row: Any, analysis: ViewerAnalysis | None) -> Any:
    if analysis is None:
        return row
    values = dict(row._mapping)
    if "entity_id" in values:
        values.update(
            analysis.metrics.get(
                str(values["entity_id"]),
                {
                    "degree": 0,
                    "pagerank": 0.0,
                    "betweenness": 0.0,
                    "community": 0,
                },
            )
        )
    elif "from_entity_id" in values and "to_entity_id" in values:
        source = analysis.metrics.get(str(values["from_entity_id"]), {}).get("community", 0)
        target = analysis.metrics.get(str(values["to_entity_id"]), {}).get("community", 0)
        values.update(
            source_community=source, target_community=target, intra_community=source == target
        )
    return SimpleNamespace(**values)
