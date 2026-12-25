"""Durable graph refresh responsibility after detached property indexing."""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import String, exists, or_
from sqlmodel import Session, col, select

from backend.models.assets.graph_executions import AssetGraphExecution
from backend.models.projects.projects import Project
from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRun
from backend.models.tables.tabular_property_index import (
    PROPERTY_INDEX_RUN_STATUSES,
    TabularOntologyPropertyIndexRun,
)

GRAPH_REFRESH_OPTION = "graph_refresh_after_property_index"
_SUCCESS = {"completed", "completed_with_errors"}


def _marker(parent: TabularOntologyMaterializationRun) -> dict:
    value = (parent.execution_options or {}).get(GRAPH_REFRESH_OPTION)
    return dict(value) if isinstance(value, dict) else {}


def _record(session: Session, parent: TabularOntologyMaterializationRun, marker: dict) -> None:
    parent.execution_options = {**(parent.execution_options or {}), GRAPH_REFRESH_OPTION: marker}
    session.add(parent)


def validate_property_index_scope(
    parent: TabularOntologyMaterializationRun, child: TabularOntologyPropertyIndexRun
) -> None:
    if (
        parent.id,
        parent.mapping_id,
        parent.project_id,
        parent.tenant_id,
        parent.project_branch_id,
    ) != (
        child.materialization_run_id,
        child.mapping_id,
        child.project_id,
        child.tenant_id,
        child.project_branch_id,
    ):
        raise ValueError("Property index graph refresh dependency has inconsistent scope")


def _enqueue(session: Session, parent: TabularOntologyMaterializationRun) -> None:
    from backend.core.ontology.branch_scope import selected_branch_scope
    from backend.modules.asset_graph.assets.network_graph_projection import (
        enqueue_network_projection_recompute,
    )

    project = session.get(Project, parent.project_id)
    if project is None or project.tenant_id != parent.tenant_id:
        raise ValueError("Materialization graph refresh project is outside its tenant")
    with selected_branch_scope(parent.project_branch_id):
        enqueue_network_projection_recompute(
            session,
            project=project,
            source="tabular_materialization_completion",
            trigger_event_at=datetime.now(timezone.utc),
        )


def defer_or_enqueue_graph_refresh(
    session: Session,
    parent: TabularOntologyMaterializationRun,
) -> None:
    """Called inside the successful parent's fenced terminal transaction."""
    if (parent.execution_options or {}).get("cache_repair_parent_run_id"):
        # Cache repair changes no graph inputs; the original run still owns
        # any pending property-index dependency and its eventual refresh.
        return
    child = session.exec(
        select(TabularOntologyPropertyIndexRun)
        .execution_options(populate_existing=True)
        .where(
            col(TabularOntologyPropertyIndexRun.materialization_run_id) == parent.id,
            col(TabularOntologyPropertyIndexRun.is_current).is_(True),
            col(TabularOntologyPropertyIndexRun.project_branch_id).is_not_distinct_from(
                parent.project_branch_id
            ),
        )
    ).one_or_none()
    if child is not None:
        validate_property_index_scope(parent, child)
    # A newer successful parent owns refresh responsibility for the same mapping.
    # Retain abandoned-child audit history without letting it block future reruns.
    older = session.exec(
        select(TabularOntologyMaterializationRun)
        .where(
            col(TabularOntologyMaterializationRun.id) != parent.id,
            col(TabularOntologyMaterializationRun.mapping_id) == parent.mapping_id,
            col(TabularOntologyMaterializationRun.project_id) == parent.project_id,
            col(TabularOntologyMaterializationRun.tenant_id).is_not_distinct_from(parent.tenant_id),
            col(TabularOntologyMaterializationRun.project_branch_id).is_not_distinct_from(
                parent.project_branch_id
            ),
            col(TabularOntologyMaterializationRun.execution_options)[GRAPH_REFRESH_OPTION][
                "state"
            ].astext
            == "waiting",
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    ).all()
    for prior in older:
        _record(
            session,
            prior,
            {**_marker(prior), "state": "superseded", "superseded_by": str(parent.id)},
        )
    if child is None:
        _enqueue(session, parent)
    elif child.status == "completed":
        _enqueue(session, parent)
        _record(session, parent, {"child_run_id": str(child.id), "state": "enqueued"})
    else:
        _record(session, parent, {"child_run_id": str(child.id), "state": "waiting"})


def lock_property_index_parent(
    session: Session, child: TabularOntologyPropertyIndexRun
) -> TabularOntologyMaterializationRun:
    """Take the dependency lock before the child's terminal fence."""
    parent = session.exec(
        select(TabularOntologyMaterializationRun)
        .where(col(TabularOntologyMaterializationRun.id) == child.materialization_run_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).one()
    validate_property_index_scope(parent, child)
    return parent


def release_property_index_graph_refresh(
    session: Session,
    child: TabularOntologyPropertyIndexRun,
) -> None:
    """Consume one exact dependency atomically with the child's fenced success."""
    parent = session.exec(
        select(TabularOntologyMaterializationRun)
        .where(
            col(TabularOntologyMaterializationRun.id) == child.materialization_run_id,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    ).one_or_none()
    if parent is None:
        raise ValueError("Property index graph refresh parent is missing")
    validate_property_index_scope(parent, child)
    marker = _marker(parent)
    if marker.get("state") != "waiting" or not child.is_current:
        return
    # The fenced terminal UPDATE deliberately does not synchronize ORM objects.
    session.refresh(child, attribute_names=["status", "rows_processed"])
    if (
        marker.get("child_run_id") != str(child.id)
        or parent.status not in _SUCCESS
        or child.status != "completed"
    ):
        raise ValueError("Property index graph refresh dependency is not ready")
    from backend.modules.ontology.tabular_mapping.property_index_coverage import publish_coverage

    publish_coverage(session, child)
    _enqueue(session, parent)
    _record(session, parent, {**marker, "state": "enqueued"})


def graph_refresh_dependencies_ready():
    """Queue admission, including reader polls and retries, honors pending children.

    A graph refresh waits while the property-index run its parent's marker
    names is still working: completion consumes the marker in the same
    transaction as the child's success and enqueues the refresh. A failed or
    cancelled child no longer holds the graph back. It cannot finish, and
    nothing retries it until an operator re-materializes the mapping, so
    waiting on it left the projection queued and overdue indefinitely while
    the entities the parent wrote never reached the graph. The graph builds
    with the typed coverage that exists; a recovery run repoints the marker at
    its replacement child, which blocks again while it works and re-enqueues
    the refresh when it completes. The marker itself stays as audit evidence.
    Historical unmarked work is unaffected.
    """
    parent = TabularOntologyMaterializationRun
    execution = AssetGraphExecution
    child = TabularOntologyPropertyIndexRun
    active_child = exists(
        select(child.id)
        .where(
            col(child.id).cast(String)
            == col(parent.execution_options)[GRAPH_REFRESH_OPTION]["child_run_id"].astext,
            col(child.materialization_run_id) == col(parent.id),
            col(child.status).notin_(PROPERTY_INDEX_RUN_STATUSES.terminal),
        )
        .correlate(parent)
    )
    pending = exists(
        select(parent.id).where(
            col(parent.project_id).cast(String) == col(execution.partition_key),
            col(parent.tenant_id).is_not_distinct_from(col(execution.tenant_id)),
            col(parent.project_branch_id).is_not_distinct_from(col(execution.project_branch_id)),
            col(parent.execution_options)[GRAPH_REFRESH_OPTION]["state"].astext == "waiting",
            active_child,
        )
    )
    return or_(col(execution.asset_key) != "network_graph_projection", ~pending)
