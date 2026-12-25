"""A supervised SQL query honors a committed historical table checkout."""

import pandas as pd
import pytest
from sqlmodel import Session

from backend.config import settings
from backend.core.agent.project_sql_query_tool import QueryProjectSqlTool
from backend.core.auth.base import AuthUser
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.tests.core.agent.test_sql_exec_branch_overrides import (
    _checkout_user_to_old_txn,
    _seed_two_versions,
)
from backend.tests.support.spreadsheet_process_fixtures import (
    committed_workbook as committed_workbook,
)
from backend.tests.support.spreadsheet_process_fixtures import redis_url as redis_url


@pytest.mark.integration
@pytest.mark.asyncio
async def test_isolated_sql_honors_a_users_historical_checkout(
    redis_url, engine, committed_workbook, monkeypatch, tmp_path
):
    monkeypatch.setattr(settings, "object_storage_local_root", str(tmp_path))
    monkeypatch.setattr("backend.core.tables.iceberg.catalog._cached_catalog", None)
    user_id, project_id, _, tenant_id = committed_workbook
    caller = AuthUser(
        user_id=str(user_id),
        email=f"{user_id}@test.local",
        display_name="Reader",
        tenant_id=tenant_id,
    )
    with tenant_scope(tenant_id), principal_scope(AccessPrincipal("user", str(user_id))):
        with Session(engine) as session:
            project = session.get(Project, project_id)
            user = session.get(User, user_id)
            assert project is not None and user is not None
            table, old_txn, new_txn = _seed_two_versions(
                session,
                project,
                name="checkout",
                first=pd.DataFrame({"v": [1]}),
                second=pd.DataFrame({"v": [99]}),
            )
            _checkout_user_to_old_txn(
                session,
                user=user,
                table=table,
                head_txn_id=new_txn,
                pinned_txn_id=old_txn,
            )
            table_name = table.pg_table_name
        tool = QueryProjectSqlTool(
            lambda: Session(engine), project_id, [], user_id=user_id, auth_user=caller
        )
        result = await tool.execute({"action": "sql", "sql": f'SELECT v FROM "{table_name}"'})
    assert result.get("rows") == [{"v": 1}], result
