"""Actual raw SQL SELECT and CTAS share authenticated input and output floors."""

import asyncio
import uuid

import pytest

from backend.core.agent.authorized_tools import AuthorizedTool
from backend.core.agent.contracts import AgentInvocationContext
from backend.core.agent.sql_exec.tool import ExecProjectSqlTool
from backend.core.auth.base import AuthUser
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.modules.assets import AssetKind
from backend.modules.permissions.data_access.contributions import set_source_contributions
from backend.modules.permissions.data_access.operation_requirements import set_rule_operations
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.core.agent.sql_exec_tool_test_helpers import sales_table as sales_table
from backend.tests.integration.tabular.test_governed_table_reader import native_storage as native_storage
from backend.tests.integration.agent.test_pipeline_agent_sql_floors import _agent
from backend.tests.integration.pipelines.test_pipeline_artifact_floors import _declassify
from backend.tests.support.guest_access import owner_role

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("restriction", ["read", "export"])
def test_actual_select_and_ctas_retain_floor_before_first_table_publication(
    db_session, project, admin_user, admin_client, session_factory, sales_table, restriction
):
    admin_client.headers["X-Tenant-Id"] = str(project.tenant_id)
    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(project.owner_id))),
    ):
        _, original, conversation, node, keys, rule, grant = _agent(
            db_session, project, admin_user, session_factory, restriction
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
                    contributions=[(AssetKind.DATATABLE, sales_table.id, requirement)],
                )
            else:
                set_rule_operations(
                    db_session,
                    project.id,
                    AssetKind.DATATABLE,
                    sales_table.id,
                    classification,
                    frozenset({"export"}),
                    requirement,
                    {},
                )
        db_session.commit()
        caller = AuthUser(
            user_id=str(project.owner_id),
            email=admin_user.email,
            display_name=admin_user.display_name,
            is_admin=True,
            tenant_id=project.tenant_id,
        )
        tool = AuthorizedTool(
            ExecProjectSqlTool(session_factory, project.id, [], user_id=project.owner_id),
            session_factory=session_factory,
            project_id=project.id,
            caller=caller,
        )
        tool.set_invocation_context(
            AgentInvocationContext(
                conversation_id=conversation.id,
                tool_name="exec_project_sql",
                tool_call_id="ctas",
                model_id="codex-test",
                turn_index=1,
                user_id=project.owner_id,
            )
        )
        query = (
            f'SELECT sum(amount) AS total FROM "{sales_table.pg_table_name}" '
            "WHERE product='widget'"
        )
        result = asyncio.run(tool.execute({"sql": query}))
        assert result["rows"] == [{"total": 17.25}], result
        created = asyncio.run(tool.execute({"sql": query, "save_as": "Saved total"}))
        assert "error" not in created, created
        table_id = created["table_id"]
        assert admin_client.get(f"/api/tables/{table_id}/preview").status_code == 200
        with owner_role(db_session):
            if restriction == "read":
                set_source_contributions(
                    db_session,
                    project.id,
                    source_kind="direct",
                    source_id=classification,
                    contributions=[(AssetKind.DATATABLE, sales_table.id, None)],
                )
            else:
                set_rule_operations(
                    db_session,
                    project.id,
                    AssetKind.DATATABLE,
                    sales_table.id,
                    classification,
                    frozenset(),
                    AccessRequirements(),
                    {},
                )
        _declassify(db_session, project, original, restriction, rule, grant)
    assert admin_client.get(f"/api/tables/{table_id}/preview").status_code == (
        404 if restriction == "read" else 200
    )
    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(project.owner_id))),
    ):
        from backend.modules.permissions.data_access.operation_requirements import denied_operations

        with session_factory() as viewer:
            denied = denied_operations(
                viewer, project.id, AssetKind.DATATABLE, [uuid.UUID(table_id)], "export"
            )
            assert bool(denied) is (restriction == "export")
