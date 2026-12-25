"""The supervised SQL reader cannot bypass property-level restrictions."""

import asyncio

import pytest

from backend.core.agent.ontology_query_tool import QueryOntologyTool
from backend.core.agent.project_sql_query_tool import QueryProjectSqlTool
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.modules.permissions import add_member
from backend.tests.contracts.agent.test_access_role_boundaries import _secret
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

pytestmark = [pytest.mark.contract, pytest.mark.usefixtures("reader_redis")]


def test_viewer_sql_cannot_read_sensitive_property(
    db_session, session_factory, project, normal_user
):
    normal_user.tenant_id = project.tenant_id
    db_session.add(normal_user)
    add_member(db_session, project_id=project.id, user_id=normal_user.id, role="viewer")
    db_session.commit()
    _secret(db_session, project)
    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(normal_user.id))),
    ):
        query = QueryOntologyTool(session_factory, project.id, user_id=normal_user.id)
        governed = asyncio.run(query.execute({}))
        assert governed.get("entities"), governed
        assert "audit-sensitive-value" not in str(governed), governed
        sql = QueryProjectSqlTool(session_factory, project.id, [], user_id=normal_user.id)
        result = asyncio.run(
            sql.execute(
                {
                    "action": "sql",
                    "sql": "SELECT properties->>'secret' AS secret FROM ontology_entities",
                }
            )
        )
        assert result == {
            "error": "Permission denied: use governed queries for restricted data."
        }, result
