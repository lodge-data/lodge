"""Commit and verify the network projection's durable closeout."""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable
from typing import cast

from sqlmodel import Session

from backend.core.network.projections import geo_prewarm
from backend.core.network.projections.materialization_tables import PROJECTION_ROW_TABLES
from backend.models.workspaces.network_graph_projections import NetworkGraphProjection
from backend.modules.asset_graph.runtime.deadline import GraphExecutionDeadline


def _materialize_committed_network_graph_projection(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    progress_callback: Callable[..., None] | None = None,
    deadline: GraphExecutionDeadline | None = None,
) -> NetworkGraphProjection:
    """Materialize, commit, maintain, and verify the graph projection."""

    # Imported lazily to keep the compute and closeout modules acyclic.
    from backend.core.network.projections import materialization

    projection = cast(
        NetworkGraphProjection,
        materialization.materialize_network_graph_projection(
            session,
            project_id=project_id,
            tenant_id=tenant_id,
            prewarm_binary_artifacts=False,
            progress_callback=progress_callback,
            deadline=deadline,
        ),
    )
    projection_id = projection.id
    expected_node_count = projection.node_count
    expected_edge_count = projection.edge_count
    projected_rows = expected_node_count + expected_edge_count
    if progress_callback is not None:
        progress_callback(
            "closeout_commit",
            items=0,
            total=1,
            current_sql="network_graph_projections_commit",
        )
    session.commit()
    materialization._apply_graph_timeouts(session, deadline)
    if progress_callback is not None:
        progress_callback(
            "closeout_commit",
            items=1,
            total=1,
            current_sql="network_graph_projections_commit",
            force=True,
        )
    materialization._assert_committed_projection_present(
        session,
        projection_id=projection_id,
        expected_node_count=expected_node_count,
        expected_edge_count=expected_edge_count,
        phase="materialization commit",
    )
    if session.get(type(projection), projection_id) is None:
        raise RuntimeError("network graph projection disappeared after post-commit maintenance")
    # Projection rows and the materialization event are durable before any
    # object-storage I/O. A failed artifact build can therefore be retried
    # without holding the projection transaction or duplicating its rows.
    materialization.ensure_network_graph_binary_artifact(
        session,
        projection=projection,
        include_labels=False,
        return_data=False,
        progress_callback=progress_callback,
        deadline=deadline,
    )

    def _commit_artifact() -> None:
        # Each artifact's metadata is its own resume marker; committing it
        # releases the projection row lock its publish took, so API readers
        # never wait behind the next build.
        session.commit()
        materialization._apply_graph_timeouts(session, deadline)

    _commit_artifact()
    geo_prewarm.prewarm_network_graph_geo_world_artifact(
        session,
        projection=projection,
        progress_callback=progress_callback,
        commit=_commit_artifact,
    )
    # Artifact metadata is the resume marker. Commit it before maintenance so
    # a later attempt can validate the blob and skip a valid rebuild.
    if progress_callback is not None:
        progress_callback(
            "artifact_commit",
            items=0,
            total=1,
            current_sql="network_graph_projection_artifact_commit",
        )
    session.commit()
    materialization._apply_graph_timeouts(session, deadline)
    if progress_callback is not None:
        progress_callback(
            "artifact_commit",
            items=1,
            total=1,
            current_sql="network_graph_projection_artifact_commit",
            force=True,
        )
    if progress_callback is not None:
        progress_callback(
            "projection_table_maintenance",
            items=0,
            total=len(PROJECTION_ROW_TABLES),
            current_sql="network_graph_projection_tables_analyze",
        )
    started = time.perf_counter()
    maintenance_completed = materialization.maintain_committed_network_graph_projection_tables(
        session,
        projection_id=projection_id,
        projected_rows=projected_rows,
    )
    maintenance_seconds = time.perf_counter() - started
    if progress_callback is not None:
        progress_callback(
            "projection_table_maintenance",
            items=len(PROJECTION_ROW_TABLES),
            total=len(PROJECTION_ROW_TABLES),
            current_sql="network_graph_projection_tables_analyze",
            force=True,
        )
    session.expire_all()
    refreshed_projection = session.get(type(projection), projection_id)
    if refreshed_projection is None:
        raise RuntimeError("network graph projection disappeared after materialization commit")
    metadata_json = dict(refreshed_projection.metadata_json or {})
    metadata_json["post_commit_projection_table_maintenance_sec"] = round(
        maintenance_seconds,
        3,
    )
    metadata_json["post_commit_projection_table_maintenance_completed"] = maintenance_completed
    refreshed_projection.metadata_json = metadata_json
    session.add(refreshed_projection)
    if progress_callback is not None:
        progress_callback(
            "closeout_metadata_commit",
            items=0,
            total=1,
            current_sql="network_graph_projections_metadata_commit",
        )
    session.commit()
    materialization._apply_graph_timeouts(session, deadline)
    if progress_callback is not None:
        progress_callback(
            "closeout_metadata_commit",
            items=1,
            total=1,
            current_sql="network_graph_projections_metadata_commit",
            force=True,
        )
    session.expire_all()
    refreshed = session.get(type(projection), projection_id)
    if refreshed is None:
        raise RuntimeError("network graph projection disappeared after metadata commit")
    if progress_callback is not None:
        progress_callback(
            "closeout_complete",
            items=expected_node_count + expected_edge_count,
            total=expected_node_count + expected_edge_count,
            current_sql="network_graph_projection_closeout",
            force=True,
        )
    return refreshed


# Public compatibility name retained for existing callers.
materialize_committed_network_graph_projection = _materialize_committed_network_graph_projection


__all__ = ["materialize_committed_network_graph_projection"]
