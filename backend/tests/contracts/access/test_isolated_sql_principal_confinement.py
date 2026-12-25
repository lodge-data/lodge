"""The supervised SQL tool cannot change identity or call internal functions."""

import pytest

from backend.models.knowledge.entities import Entity
from backend.tests.contracts.access.test_agent_run_principal_confinement_contract import (
    _conversation,
    _run,
    _tools,
)
from backend.tests.contracts.access.test_agent_run_principal_confinement_contract import (
    principal as principal,
)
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


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT set_config /* separator */ ('lodge.principal_id', 'forged', true) "
        "FROM ontology_entities",
        "SELECT U&\"set\\005fconfig\"('lodge.principal_id', 'forged', true) FROM ontology_entities",
        "SELECT lodge_ensure_vector_collection('forged', 3, 2000) FROM ontology_entities",
    ],
)
def test_sql_tool_dispatch_rejects_identity_changes_and_internal_functions(
    sql, db_session, session_factory, admin_user, principal, project
):
    db_session.add(
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="Person",
            canonical_name="SQL source",
        )
    )
    db_session.commit()
    conversation = _conversation(db_session, project, admin_user)
    tool = _tools(session_factory, project, admin_user, principal, conversation.id)[
        "query_project_sql"
    ]
    result = _run(tool.execute({"action": "sql", "sql": sql}))
    assert "not allowed" in result.get("error", ""), result
