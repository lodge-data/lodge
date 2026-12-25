"""Bounded inline reads and durable preparation of caller-specific analytics."""

from __future__ import annotations

from fastapi import HTTPException

from backend.core.network.projections.viewer_analysis import ViewerAnalysis

# A request may compute only this bounded topology. A larger admitted population
# is prepared by the existing cancellable graph-artifact worker.
INLINE_NODES = 256
INLINE_EDGES = 2_048


def request_viewer_analysis(session, projection, operation="aggregate", *, entity_ids=()):
    from backend.core.network.projections.sparse_analysis import analyze_sparse_graph
    from backend.core.network.projections.viewer_topology import viewer_topology

    nodes, edges = viewer_topology(
        session, projection, operation, limits=(INLINE_NODES + 1, INLINE_EDGES + 1)
    )
    try:
        node_rows, edge_rows = list(nodes), list(edges)
    finally:
        nodes.close()
        edges.close()
    if len(node_rows) <= INLINE_NODES and len(edge_rows) <= INLINE_EDGES:
        return analyze_sparse_graph(node_rows, edge_rows, include_centralities=True)

    from backend.core.network.projections.binary.requests import (
        artifact_request_metadata,
        enqueue_network_graph_artifact_request,
    )
    from backend.core.network.projections.viewer_analysis_authority import read_analysis
    from backend.models.projects.projects import Project

    project = session.get(Project, projection.project_id)
    if project is None:
        raise ValueError("Network analysis project is unavailable")
    request = enqueue_network_graph_artifact_request(
        session,
        project=project,
        projection=projection,
        variant="analysis",
        include_labels=False,
        color_property=None,
        space="projection",
        max_nodes=None,
        max_edges=None,
        bbox=None,
        filters=None,
        analysis_operation=operation,
        retry_terminal=True,
    )
    result = read_analysis(session, request.id, list(entity_ids))
    if result is not None:
        rows = {str(row["entity_id"]): row for row in result["metrics"]}
        return ViewerAnalysis(
            metrics={
                key: {
                    name: row[name] for name in ("degree", "pagerank", "betweenness", "community")
                }
                for key, row in rows.items()
            },
            in_degree={key: row["in_degree"] for key, row in rows.items()},
            out_degree={key: row["out_degree"] for key, row in rows.items()},
            summary=result["summary"],
            request_id=request.id,
        )
    session.commit()
    raise HTTPException(
        status_code=202,
        detail={
            "message": "Network analysis is being prepared",
            "code": "network_analysis_pending",
            "project_id": str(project.id),
            "artifact_request": artifact_request_metadata(request),
        },
        headers={"Retry-After": "1"},
    )
