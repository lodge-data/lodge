"""Error-path and row-limit coverage for ExecProjectSqlTool."""

from __future__ import annotations

import pytest
from sqlalchemy import func
from sqlmodel import select

from backend.core.agent.sql_exec.tool import MAX_ROWS
from backend.models.tables.data_tables import DataTable
from backend.tests.core.agent.sql_exec_tool_test_helpers import make_tool

pytestmark = pytest.mark.integration


class TestUnknownFunction:
    def test_unknown_function_returns_clean_error(self, session_factory, project, sales_table):
        """Unknown SQL functions should return an error dict instead of raising."""
        tool = make_tool(session_factory, project, sales_table)
        result = tool._execute_sync(
            {"sql": f'SELECT clearly_does_not_exist_xyz() FROM "{sales_table.pg_table_name}"'}
        )
        assert "error" in result
        assert "query failed" in result["error"].lower()


class TestRowCap:
    def test_select_truncates_at_max_rows(self, session_factory, project, sales_table, monkeypatch):
        """Shrink ``MAX_ROWS`` so we don't have to generate 500k rows."""
        monkeypatch.setattr("backend.core.agent.sql_exec.tool.MAX_ROWS", 3)
        tool = make_tool(session_factory, project, sales_table)
        result = tool._execute_sync({"sql": f'SELECT * FROM "{sales_table.pg_table_name}"'})
        assert "error" not in result, result
        assert result["row_count"] == 3
        assert result["truncated"] is True

    def test_select_not_truncated_when_under_cap(self, session_factory, project, sales_table):
        tool = make_tool(session_factory, project, sales_table)
        result = tool._execute_sync({"sql": f'SELECT * FROM "{sales_table.pg_table_name}"'})
        assert "error" not in result, result
        assert result["truncated"] is False
        assert result["row_count"] == 4
        assert result["row_count"] < MAX_ROWS

    def test_save_as_over_cap_reverts(
        self, session_factory, project, sales_table, db_session, monkeypatch
    ):
        """CTAS over MAX_ROWS drops the table instead of registering it."""
        monkeypatch.setattr("backend.core.agent.sql_exec.tool.MAX_ROWS", 2)
        tool = make_tool(session_factory, project, sales_table)
        count_stmt = select(func.count()).select_from(DataTable)
        before = db_session.exec(count_stmt).one()
        result = tool._execute_sync(
            {
                "sql": f'SELECT * FROM "{sales_table.pg_table_name}"',
                "save_as": "Oversize",
            }
        )
        after = db_session.exec(count_stmt).one()
        assert "error" in result
        assert "max allowed" in result["error"]
        assert after == before
