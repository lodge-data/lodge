"""Agent aggregates retain selected predicate floors without source IDs in output."""

import asyncio
from datetime import datetime, timezone

import pytest

from backend.core.agent.agent_project_assets import record_generated_file_asset
from backend.core.agent.authorized_tools import AuthorizedTool
from backend.core.agent.contracts import AgentInvocationContext
from backend.core.agent.project_sql_query_tool import QueryProjectSqlTool
from backend.core.auth.base import AuthUser
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.communications.conversations import Conversation
from backend.modules.managed_pipelines.graph.execution import ExecutionNode
from backend.modules.managed_pipelines.runtime.snapshot_capture import seal_node_inputs
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.tests.integration.pipelines.test_pipeline_artifact_floors import _declassify, _prepared
from backend.tests.support.isolated_reader_fixtures import db_session as db_session
from backend.tests.support.isolated_reader_fixtures import engine as engine
from backend.tests.support.isolated_reader_fixtures import owner_engine as owner_engine
from backend.tests.support.isolated_reader_fixtures import (
    reader_database_template as reader_database_template,
)
from backend.tests.support.isolated_reader_fixtures import (
    reader_database_url as reader_database_url,
)
from backend.tests.support.isolated_reader_fixtures import reader_redis as reader_redis
from backend.tests.support.pipeline_writebacks import _persist_notification_run

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("reader_redis")]


def _agent(session, project, user, session_factory, restriction):
    source, _, _, _, keys, rule, grant = _prepared(session, project, restriction)
    node = _persist_notification_run(session, project, config={})
    node.node_type, node.status, node.started_at = "agent_run", "pending", None
    session.add(node)
    session.commit()
    definition = ExecutionNode(
        node_key=node.node_key, node_type="agent_run", config={}, dependencies=[], enabled=True
    )
    seal_node_inputs(
        session,
        project=project,
        definition_node=definition,
        run_node=node,
        run_nodes={node.node_key: node},
    )
    conversation = Conversation(
        project_id=project.id,
        tenant_id=project.tenant_id,
        user_id=project.owner_id,
        title="SQL evidence",
    )
    session.add(conversation)
    session.flush()
    node.status, node.started_at = "running", datetime.now(timezone.utc)
    node.counts = {"conversation_id": str(conversation.id)}
    session.add(node)
    session.commit()
    caller = AuthUser(
        user_id=str(user.id),
        email=user.email,
        display_name=user.display_name,
        tenant_id=project.tenant_id,
        is_admin=True,
    )
    sql = AuthorizedTool(
        QueryProjectSqlTool(
            session_factory, project.id, [], user_id=project.owner_id, auth_user=caller
        ),
        session_factory=session_factory,
        project_id=project.id,
        caller=caller,
    )
    sql.set_invocation_context(
        AgentInvocationContext(
            conversation_id=conversation.id,
            model_id="codex-test",
            tool_name="query_project_sql",
            tool_call_id="aggregate",
            turn_index=1,
            user_id=project.owner_id,
        )
    )
    return sql, source, conversation, node, keys, rule, grant


@pytest.mark.parametrize("restriction", ["read", "export"])
@pytest.mark.parametrize(
    "query",
    [
        "SELECT count(*) AS n FROM ontology_entities WHERE properties->>'status'='Original'",
        "WITH selected AS (SELECT properties->>'status' AS state FROM ontology_entities) "
        "SELECT count(*) AS n FROM selected WHERE state='Original'",
    ],
)
def test_actual_protected_predicate_count_retains_floor_on_file(
    db_session,
    project,
    admin_user,
    admin_client,
    session_factory,
    monkeypatch,
    tmp_path,
    restriction,
    query,
):
    storage = LocalFilesystemBackend(tmp_path)
    monkeypatch.setattr("backend.core.files.persistence.get_object_storage", lambda: storage)
    monkeypatch.setattr("backend.api.files.common.get_object_storage", lambda: storage)
    admin_client.headers["X-Tenant-Id"] = str(project.tenant_id)
    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(project.owner_id))),
    ):
        tool, source, conversation, node, keys, rule, grant = _agent(
            db_session, project, admin_user, session_factory, restriction
        )
        result = asyncio.run(tool.execute({"action": "sql", "sql": query}))
        assert result.get("rows") == [{"n": 1}], result
        assert not result["source_refs"]
        file, _, _ = record_generated_file_asset(
            db_session,
            conversation_id=conversation.id,
            project_id=project.id,
            tenant_id=project.tenant_id,
            actor_id=project.owner_id,
            content=b"%PDF-1.7\ncount=1\n%%EOF",
            filename="count.pdf",
            content_type="application/pdf",
        )
        db_session.commit()
        identity = file.id
        _declassify(db_session, project, source, restriction, rule, grant)
    url = f"/api/projects/{project.id}/files/{identity}/content"
    assert admin_client.get(url).status_code == (404 if restriction == "read" else 200)
    assert admin_client.get(url + "?download=true").status_code == (
        404 if restriction == "read" else 403
    )
