"""SQL agent table readers honour user checkouts.

Pins the contract that the agent SQL path resolves
``data_table_checkouts`` rows into per-table transaction overrides
before each query, so a user pinned to branch X (or to a historical
transaction within branch X) sees rows from that commit instead of
the live transaction.
"""

from __future__ import annotations

import asyncio
import uuid

import pandas as pd
import pytest
from sqlmodel import Session

from backend.core.agent.project_sql_query_tool import QueryProjectSqlTool
from backend.core.agent.sql_exec.tool import ExecProjectSqlTool
from backend.core.tables.ingestion.core import create_table_from_dataframe
from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.models.tables.branches import DataTableBranch
from backend.models.tables.checkouts import DataTableCheckout
from backend.models.tables.data_tables import DataTable

pytestmark = pytest.mark.integration


def _seed_two_versions(
    db_session: Session,
    project: Project,
    *,
    name: str,
    first: pd.DataFrame,
    second: pd.DataFrame,
) -> tuple[DataTable, uuid.UUID, uuid.UUID]:
    """Seed a DataTable with two transactions on a linear chain.

    Returns ``(live_table, first_transaction_id, second_transaction_id)``.
    The live table's ``live_transaction_id`` equals the second.
    """
    table = create_table_from_dataframe(
        session=db_session,
        project_id=project.id,
        display_name=name,
        df=first,
        source_filename=f"{name}.csv",
    )
    first_txn_id = table.live_transaction_id
    table = create_table_from_dataframe(
        session=db_session,
        project_id=project.id,
        display_name=name,
        df=second,
        source_filename=f"{name}.csv",
        target_datatable_id=table.id,
    )
    second_txn_id = table.live_transaction_id
    assert first_txn_id != second_txn_id
    return table, first_txn_id, second_txn_id


def _meta(table: DataTable) -> dict:
    return {
        "id": str(table.id),
        "pg_table_name": table.pg_table_name,
        "display_name": table.display_name,
        "columns": table.columns,
        "row_count": table.row_count,
    }


def _checkout_user_to_old_txn(
    db_session: Session,
    *,
    user: User,
    table: DataTable,
    head_txn_id: uuid.UUID,
    pinned_txn_id: uuid.UUID,
) -> DataTableBranch:
    """Create a branch pointing at the live head, then check the
    user out at an older transaction. Mirrors the "user is reading
    history" case this test cares about."""
    branch = DataTableBranch(
        datatable_id=table.id,
        tenant_id=table.tenant_id,
        name="working",
        head_transaction_id=head_txn_id,
        is_default=False,
    )
    db_session.add(branch)
    db_session.commit()
    db_session.refresh(branch)
    db_session.add(
        DataTableCheckout(
            datatable_id=table.id,
            tenant_id=table.tenant_id,
            user_id=user.id,
            branch_id=branch.id,
            transaction_id=pinned_txn_id,
            status="detached",
        )
    )
    db_session.commit()
    return branch


def _run(coro):
    return asyncio.run(coro)


class TestExecProjectSqlBranchOverrides:
    def test_no_user_id_is_refused(
        self,
        session_factory,
        db_session: Session,
        project: Project,
    ) -> None:
        # Agent SQL reads as the agent's person: without one there is no
        # principal to evaluate the agent operation for, so nothing is read.
        table, _, _ = _seed_two_versions(
            db_session,
            project,
            name="anon",
            first=pd.DataFrame({"v": [1]}),
            second=pd.DataFrame({"v": [99]}),
        )
        tool = ExecProjectSqlTool(session_factory, project.id, [_meta(table)], user_id=None)
        with pytest.raises(PermissionError):
            _run(tool.execute({"sql": f'SELECT v FROM "{table.pg_table_name}"'}))

    def test_owner_serves_live_transaction(
        self,
        session_factory,
        db_session: Session,
        project: Project,
    ) -> None:
        table, _, _ = _seed_two_versions(
            db_session,
            project,
            name="live",
            first=pd.DataFrame({"v": [1]}),
            second=pd.DataFrame({"v": [99]}),
        )
        tool = ExecProjectSqlTool(
            session_factory, project.id, [_meta(table)], user_id=project.owner_id
        )
        result = _run(tool.execute({"sql": f'SELECT v FROM "{table.pg_table_name}"'}))
        assert result.get("rows") == [{"v": 99}], result

    def test_user_pinned_to_old_txn_sees_historical_rows(
        self,
        session_factory,
        db_session: Session,
        project: Project,
        admin_user: User,
    ) -> None:
        # User checked out the working branch at the OLD transaction.
        # The agent SELECT should serve rows from the old commit, not
        # the live one.
        table, old_txn, new_txn = _seed_two_versions(
            db_session,
            project,
            name="historical",
            first=pd.DataFrame({"v": [1]}),
            second=pd.DataFrame({"v": [99]}),
        )
        _checkout_user_to_old_txn(
            db_session,
            user=admin_user,
            table=table,
            head_txn_id=new_txn,
            pinned_txn_id=old_txn,
        )
        tool = ExecProjectSqlTool(
            session_factory,
            project.id,
            [_meta(table)],
            user_id=admin_user.id,
        )
        result = _run(tool.execute({"sql": f'SELECT v FROM "{table.pg_table_name}"'}))
        assert result["rows"] == [{"v": 1}]

    def test_user_with_no_checkout_falls_back_to_live(
        self,
        session_factory,
        db_session: Session,
        project: Project,
        admin_user: User,
    ) -> None:
        # The user_id is set but there's no checkout row for this
        # table — overrides dict is empty, live transaction is used.
        table, _, _ = _seed_two_versions(
            db_session,
            project,
            name="nocheckout",
            first=pd.DataFrame({"v": [1]}),
            second=pd.DataFrame({"v": [42]}),
        )
        tool = ExecProjectSqlTool(
            session_factory,
            project.id,
            [_meta(table)],
            user_id=admin_user.id,
        )
        result = _run(tool.execute({"sql": f'SELECT v FROM "{table.pg_table_name}"'}))
        assert result["rows"] == [{"v": 42}]

    def test_archived_branch_falls_back_to_live(
        self,
        session_factory,
        db_session: Session,
        project: Project,
        admin_user: User,
    ) -> None:
        # User has a checkout pointing at a branch the operator
        # archived. The override resolver should drop the stale
        # entry, falling back to live for the read.
        from datetime import datetime, timezone

        table, old_txn, new_txn = _seed_two_versions(
            db_session,
            project,
            name="stalebranch",
            first=pd.DataFrame({"v": [1]}),
            second=pd.DataFrame({"v": [42]}),
        )
        branch = _checkout_user_to_old_txn(
            db_session,
            user=admin_user,
            table=table,
            head_txn_id=new_txn,
            pinned_txn_id=old_txn,
        )
        branch.archived_at = datetime.now(timezone.utc)
        db_session.add(branch)
        db_session.commit()

        tool = ExecProjectSqlTool(
            session_factory,
            project.id,
            [_meta(table)],
            user_id=admin_user.id,
        )
        result = _run(tool.execute({"sql": f'SELECT v FROM "{table.pg_table_name}"'}))
        # Live transaction (post-archive fallback).
        assert result["rows"] == [{"v": 42}]


class TestQueryProjectSqlBranchOverrides:
    def test_query_project_sql_honours_checkout(
        self,
        session_factory,
        db_session: Session,
        project: Project,
        admin_user: User,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from backend.core.tables import duckdb

        original = duckdb.query_multi_table_arrow
        fetch_limits = []

        def capture(*args, **kwargs):
            fetch_limits.append(kwargs.get("max_rows"))
            return original(*args, **kwargs)

        monkeypatch.setattr(duckdb, "query_multi_table_arrow", capture)
        table, old_txn, new_txn = _seed_two_versions(
            db_session,
            project,
            name="qt",
            first=pd.DataFrame({"v": [1]}),
            second=pd.DataFrame({"v": [99]}),
        )
        _checkout_user_to_old_txn(
            db_session,
            user=admin_user,
            table=table,
            head_txn_id=new_txn,
            pinned_txn_id=old_txn,
        )
        tool = QueryProjectSqlTool(
            session_factory,
            project.id,
            [_meta(table)],
            user_id=admin_user.id,
        )
        result = tool._execute_sync(
            {
                "action": "sql",
                "sql": f'SELECT v FROM "{table.pg_table_name}"',
            }
        )
        assert result["rows"] == [{"v": 1}]
        assert fetch_limits == [201]
