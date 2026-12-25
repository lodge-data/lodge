"""SQL stages current viewer analytics and retains its actual graph population."""

import asyncio
import uuid

import pytest
from sqlalchemy import text

from backend.core.agent.agent_project_assets import record_generated_file_asset
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.modules.assets import AssetKind
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.modules.permissions.data_access.contributions import set_source_contributions
from backend.modules.permissions.data_access.operation_requirements import set_rule_operations
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.core.agent.test_project_sql_query_tool import _graph_fixture
from backend.tests.integration.agent.test_pipeline_agent_sql_floors import _agent
from backend.tests.integration.pipelines.test_pipeline_artifact_floors import _declassify
from backend.tests.support.guest_access import owner_role
from backend.tests.support.isolated_reader_fixtures import (
    db_session as db_session,
)
from backend.tests.support.isolated_reader_fixtures import (
    engine as engine,
)
from backend.tests.support.isolated_reader_fixtures import (
    owner_engine as owner_engine,
)
from backend.tests.support.isolated_reader_fixtures import (
    reader_database_template as reader_database_template,
)
from backend.tests.support.isolated_reader_fixtures import (
    reader_database_url as reader_database_url,
)
from backend.tests.support.isolated_reader_fixtures import reader_redis as reader_redis

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("reader_redis")]


@pytest.mark.parametrize("restriction", ["read", "export"])
def test_sql_uses_current_metrics_and_retains_historical_graph_floor(
    db_session,
    project,
    admin_user,
    admin_client,
    session_factory,
    monkeypatch,
    tmp_path,
    restriction,
):
    storage = LocalFilesystemBackend(tmp_path)
    monkeypatch.setattr("backend.core.files.persistence.get_object_storage", lambda: storage)
    monkeypatch.setattr("backend.api.files.common.get_object_storage", lambda: storage)
    admin_client.headers["X-Tenant-Id"] = str(project.tenant_id)
    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(project.owner_id))),
    ):
        tool, original, conversation, node, keys, rule, grant = _agent(
            db_session, project, admin_user, session_factory, restriction
        )
        projection = _graph_fixture(db_session, project)
        identity = db_session.scalar(
            text(
                "SELECT entity_id FROM network_graph_projection_nodes "
                "WHERE projection_id=:p LIMIT 1"
            ),
            {"p": projection.id},
        )
        requirement = AccessRequirements(
            frozenset({ScopeRequirement(keys.dimension, frozenset({keys.keys["approved"]}))})
        )
        classification = uuid.uuid4()
        with owner_role(db_session):
            if restriction == "read":
                set_source_contributions(
                    db_session,
                    project.id,
                    source_kind="direct",
                    source_id=classification,
                    contributions=[(AssetKind.ENTITY, identity, requirement)],
                )
            else:
                set_rule_operations(
                    db_session,
                    project.id,
                    AssetKind.ENTITY,
                    identity,
                    classification,
                    frozenset({"export"}),
                    requirement,
                    {},
                )
            db_session.execute(
                text(
                    "UPDATE network_graph_projection_nodes SET degree=999,pagerank=999 "
                    "WHERE projection_id=:p"
                ),
                {"p": projection.id},
            )
        db_session.commit()
        result = asyncio.run(
            tool.execute(
                {"action": "sql", "sql": "SELECT label,degree FROM graph_nodes ORDER BY label"}
            )
        )
        assert "error" not in result, result
        assert len(result["rows"]) == 2
        assert {row["degree"] for row in result["rows"]} == {1}
        refused = asyncio.run(
            tool.execute({"action": "sql", "sql": "SELECT x,y,lod_rank FROM graph_nodes"})
        )
        assert "unavailable in SQL" in refused["error"]
        file, _, _ = record_generated_file_asset(
            db_session,
            conversation_id=conversation.id,
            project_id=project.id,
            tenant_id=project.tenant_id,
            actor_id=project.owner_id,
            content=b"%PDF-1.7\nGraph degree=1\n%%EOF",
            filename="graph.pdf",
            content_type="application/pdf",
        )
        db_session.commit()
        file_id = file.id
        with owner_role(db_session):
            if restriction == "read":
                set_source_contributions(
                    db_session,
                    project.id,
                    source_kind="direct",
                    source_id=classification,
                    contributions=[(AssetKind.ENTITY, identity, None)],
                )
            else:
                set_rule_operations(
                    db_session,
                    project.id,
                    AssetKind.ENTITY,
                    identity,
                    classification,
                    frozenset(),
                    AccessRequirements(),
                    {},
                )
        _declassify(db_session, project, original, restriction, rule, grant)
    url = f"/api/projects/{project.id}/files/{file_id}/content"
    assert admin_client.get(url).status_code == (404 if restriction == "read" else 200)
    assert admin_client.get(url + "?download=true").status_code == (
        404 if restriction == "read" else 403
    )
