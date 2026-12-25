"""Ontology status reads completed network totals in the checked-out scope."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import event

from backend.api.admin_ontology.live_status import build_live_status
from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.models.workspaces.network_graph_projections import NetworkGraphProjection

pytestmark = pytest.mark.integration


def _snapshot(session, project, *, branch=None, tenant=None, nodes=200, edges=4000):
    row = NetworkGraphProjection(
        project_id=project.id,
        tenant_id=tenant or project.tenant_id,
        project_branch_id=branch,
        graph_signature=f"snapshot-{uuid.uuid4()}",
        layout_algorithm="test-layout",
        node_count=nodes,
        edge_count=edges,
    )
    session.add(row)
    session.commit()
    return row


def test_status_uses_complete_snapshot_without_scanning_relationship_storage(db_session, project):
    _snapshot(db_session, project)
    queries = []

    def record(_conn, _cursor, statement, _parameters, _context, _executemany):
        queries.append(statement.lower())

    connection = db_session.connection()
    event.listen(connection, "before_cursor_execute", record)
    try:
        graph = build_live_status(db_session, project=project).graph
    finally:
        event.remove(connection, "before_cursor_execute", record)
    assert graph.entities == 200
    assert graph.relationships == 4000
    assert not any(
        "entity_relationships" in sql or "tabular_relationship_bundles" in sql for sql in queries
    )


def test_status_keeps_last_completed_snapshot_during_rebuild(db_session, project):
    row = _snapshot(db_session, project)
    row.metadata_json = {"active_entity_graph_revision_id": "__invalidated__"}
    db_session.add(row)
    db_session.commit()
    assert build_live_status(db_session, project=project).graph.relationships == 4000


def test_status_prefers_own_branch_and_never_exposes_sibling_counts(db_session, project):
    branches = [
        ProjectBranch(project_id=project.id, tenant_id=project.tenant_id, name=name)
        for name in ("selected", "sibling", "unbuilt")
    ]
    db_session.add_all(branches)
    db_session.commit()
    selected, sibling, unbuilt = [row.id for row in branches]
    with project_branch_scope(selected):
        _snapshot(db_session, project, branch=selected, nodes=3, edges=7)
    with project_branch_scope(sibling):
        _snapshot(db_session, project, branch=sibling, nodes=999, edges=9999)
    # Main was rebuilt later, but the selected branch owns its own snapshot.
    _snapshot(db_session, project, nodes=1, edges=2)
    with project_branch_scope(selected):
        assert build_live_status(db_session, project=project).graph.model_dump() == {
            "entities": 3,
            "relationships": 7,
        }
    with project_branch_scope(unbuilt):
        assert build_live_status(db_session, project=project).graph.relationships == 2
    assert build_live_status(db_session, project=project).graph.relationships == 2


def test_status_isolates_snapshot_project_and_tenant(db_session, project):
    other = Project(name="Other network", owner_id=project.owner_id, tenant_id=project.tenant_id)
    db_session.add(other)
    db_session.commit()
    _snapshot(db_session, other)
    _snapshot(db_session, project, tenant=uuid.uuid4())
    assert build_live_status(db_session, project=project).graph.model_dump() == {
        "entities": None,
        "relationships": None,
    }
