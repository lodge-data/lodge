"""Raw SQL must respect branch visibility and each exposed data domain."""

import uuid

import pytest
from sqlmodel import select

from backend.core.agent.project_sql_query_tool import QueryProjectSqlTool
from backend.core.network.projections.inputs_watermark import (
    INPUTS_AS_OF_KEY,
    read_inputs_watermark,
)
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.models.project_branches import ProjectBranch
from backend.models.workspaces.network_graph_projections import NetworkGraphProjectionNode
from backend.tests.contracts.agent.test_access_role_boundaries import _caller
from backend.tests.core.agent.test_project_sql_query_tool import _graph_fixture

pytestmark = pytest.mark.contract


def test_main_graph_sql_cannot_read_a_branch_entity(db_session, session_factory, project):
    projection = _graph_fixture(db_session, project)
    branch = ProjectBranch(
        project_id=project.id,
        tenant_id=project.tenant_id,
        name=f"isolated-{uuid.uuid4().hex}",
        created_by=project.owner_id,
    )
    db_session.add(branch)
    db_session.commit()
    with selected_branch_scope(branch.id):
        hidden = Entity(
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_type="organization",
            canonical_name="Hidden branch entity",
            properties={"secret": "branch-secret"},
        )
        hidden_id = hidden.id
        db_session.add(hidden)
        db_session.commit()
    # Projection rows are a cache, not authority. A stale cache must not widen
    # the selected branch's identity and field visibility.
    template = db_session.exec(
        select(NetworkGraphProjectionNode).where(
            NetworkGraphProjectionNode.projection_id == projection.id
        )
    ).first()
    values = template.model_dump(exclude={"id", "entity_id", "created_at", "updated_at"})
    db_session.add(NetworkGraphProjectionNode(**values, entity_id=hidden_id))
    db_session.commit()
    # Keep the deliberately polluted cache fresh so the test reaches the row
    # visibility guard rather than being rejected for a missing input watermark.
    projection.metadata_json = {
        **(projection.metadata_json or {}),
        INPUTS_AS_OF_KEY: read_inputs_watermark().isoformat(),
    }
    projection.updated_at = utcnow()
    db_session.add(projection)
    db_session.commit()
    tool = QueryProjectSqlTool(session_factory, project.id, [], user_id=project.owner_id)
    result = tool._execute_sync(
        {"action": "sql", "sql": "SELECT label, properties FROM graph_nodes"}
    )
    assert "error" not in result, result
    assert "Hidden branch entity" not in str(result)
    assert "branch-secret" not in str(result)
    assert result["rows"], "authorized Main graph records must remain available"
    assert result["graph_projection"]["node_count"] == len(result["rows"])
    catalog = tool._execute_sync({"action": "catalog", "scope": "graph"})
    counts = {row["name"]: row["row_count"] for row in catalog["rows"]}
    assert counts["graph_nodes"] == len(result["rows"])
    assert counts["ontology_entities"] == len(result["rows"])
    projection_rows = tool._execute_sync(
        {"action": "sql", "sql": "SELECT node_count FROM graph_projection"}
    )
    assert projection_rows["rows"][0]["node_count"] == len(result["rows"])


def test_ontology_read_does_not_grant_operation_run_catalog(
    db_session,
    session_factory,
    project,
    normal_user,
):
    caller = _caller(db_session, project, normal_user, ["project.read", "ontology.data.read"])
    tool = QueryProjectSqlTool(
        session_factory, project.id, [], user_id=normal_user.id, auth_user=caller
    )
    catalog = tool._execute_sync({"action": "catalog", "scope": "graph"})
    assert "error" in catalog
    entities = tool._execute_sync({"action": "sql", "sql": "SELECT label FROM ontology_entities"})
    assert "error" not in entities, entities
    runs = tool._execute_sync(
        {"action": "sql", "sql": "SELECT status FROM ontology_operation_runs"}
    )
    assert "error" in runs
