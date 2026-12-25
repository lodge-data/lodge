"""Progress and event responses retain input floors even without output artifacts."""

import asyncio

import pytest

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.tests.integration.agent.test_pipeline_agent_sql_floors import _agent
from backend.tests.integration.pipelines.test_pipeline_artifact_floors import _declassify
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

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("reader_redis")]


@pytest.mark.parametrize("restriction", ["read", "export"])
def test_counts_and_events_use_current_viewer_and_retained_input_floor(
    db_session, project, admin_user, admin_client, session_factory, restriction
):
    admin_client.headers["X-Tenant-Id"] = str(project.tenant_id)
    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(project.owner_id))),
    ):
        tool, source, conversation, node, keys, rule, grant = _agent(
            db_session, project, admin_user, session_factory, restriction
        )
        result = asyncio.run(
            tool.execute(
                {
                    "action": "sql",
                    "sql": (
                        "SELECT count(*) AS n FROM ontology_entities "
                        "WHERE properties->>'status'='Original'"
                    ),
                }
            )
        )
        assert result["rows"] == [{"n": 1}]
        node.counts = {**node.counts, "progress": "Original secret status"}
        db_session.add(node)
        db_session.commit()
        run_id = node.run_id
        prefix = f"/api/admin/pipelines/runs/{run_id}"
        assert admin_client.get(prefix).status_code == 200
        assert admin_client.get(prefix + "/events").status_code == 200
        _declassify(db_session, project, source, restriction, rule, grant)
    expected = 403 if restriction == "read" else 200
    assert admin_client.get(prefix).status_code == expected
    assert admin_client.get(prefix + "/events").status_code == expected
    controls = admin_client.get(prefix, params={"include_unavailable": "true"})
    assert controls.status_code == 200, controls.text
    body = controls.json()
    assert body["content_withheld"] is (restriction == "read")
    if restriction == "read":
        assert body["aggregate_counts"] == {}
        assert body["nodes"][0]["counts"] == {}
        assert "Original secret status" not in controls.text
