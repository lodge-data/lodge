"""Prepare caller-specific analytics under a signed durable requesting identity."""

from contextlib import nullcontext
from dataclasses import replace

from backend.core.middleware.principal_context import principal_scope
from backend.core.network.projections.binary.build_control import checkpoint
from backend.core.network.projections.viewer_analysis import projection_viewer_analysis
from backend.core.network.projections.viewer_analysis_authority import (
    analysis_context,
    complete_analysis,
    store_analysis_rows,
)
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.modules.asset_graph.runtime.deadline import graph_execution_scope
from backend.modules.permissions.disclosure import public_disclosure


def build_viewer_analysis(session, request, projection, monitor, deadline):
    from backend.workers.runtime import get_session

    binding = analysis_context(session, request.id)
    disclosure = public_disclosure() if binding["embed"] else nullcontext()
    # The durable request session is privileged worker state. Open the source
    # session after restoring the reader so it is a non-owner governed session.
    with (
        principal_scope(replace(binding["principal"], viewer_project_id=projection.project_id)),
        selected_branch_scope(request.project_branch_id),
        disclosure,
        get_session() as source,
    ):
        with graph_execution_scope(source, deadline, monitor):
            analysis = projection_viewer_analysis(
                source,
                projection,
                binding["operation"],
                progress=lambda phase, done, total: checkpoint(
                    phase, done, total, force_cancel=True
                ),
            )
    # Publication helpers require the reviewed system worker scope. Their signed
    # commands are bound to the durable reader and recheck its live admission.
    batch = []
    relationships = 0
    for processed, entity_id in enumerate(analysis.metrics, 1):
        incoming = analysis.in_degree[entity_id]
        outgoing = analysis.out_degree[entity_id]
        relationships += outgoing
        batch.append(
            {
                "entity_id": entity_id,
                **analysis.metrics[entity_id],
                "in_degree": incoming,
                "out_degree": outgoing,
            }
        )
        if len(batch) == 1_000:
            checkpoint("saving_analysis", processed, len(analysis.metrics), force_cancel=True)
            store_analysis_rows(session, request.id, batch)
            session.commit()
            batch.clear()
    if batch:
        store_analysis_rows(session, request.id, batch)
    summary = {
        "entities": len(analysis.metrics),
        "relationships": relationships,
        "community_sizes": analysis.communities,
        "type_counts": analysis.summary["type_counts"],
        "relationship_type_counts": analysis.summary["relationship_type_counts"],
    }
    complete_analysis(session, request.id, summary)
    monitor.progress("analysis_complete", summary["entities"], summary["entities"], force=True)
    return {"node_count": summary["entities"], "edge_count": relationships}
