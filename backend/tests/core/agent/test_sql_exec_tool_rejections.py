"""Rejection guardrail coverage for ExecProjectSqlTool."""

from __future__ import annotations

import pytest

from backend.tests.core.agent.sql_exec_tool_test_helpers import make_tool

pytestmark = pytest.mark.integration


class TestRejections:
    def test_multiple_statements_rejected(self, session_factory, project):
        tool = make_tool(session_factory, project)
        result = tool._execute_sync({"sql": "SELECT 1; SELECT 2;"})
        assert "error" in result
        assert "single" in result["error"].lower()

    def test_ddl_without_save_as_rejected(self, session_factory, project):
        tool = make_tool(session_factory, project)
        result = tool._execute_sync({"sql": "CREATE TABLE foo (x int)"})
        assert "error" in result
        assert "SELECT" in result["error"]

    def test_insert_rejected(self, session_factory, project, sales_table):
        tool = make_tool(session_factory, project, sales_table)
        result = tool._execute_sync(
            {"sql": f"INSERT INTO \"{sales_table.pg_table_name}\" VALUES (5, 'x', 1.0)"}
        )
        assert "error" in result
        assert "SELECT" in result["error"]

    def test_update_rejected(self, session_factory, project, sales_table):
        tool = make_tool(session_factory, project, sales_table)
        result = tool._execute_sync({"sql": f'UPDATE "{sales_table.pg_table_name}" SET amount = 0'})
        assert "error" in result
        assert "SELECT" in result["error"]

    def test_delete_rejected(self, session_factory, project, sales_table):
        tool = make_tool(session_factory, project, sales_table)
        result = tool._execute_sync({"sql": f'DELETE FROM "{sales_table.pg_table_name}"'})
        assert "error" in result
        assert "SELECT" in result["error"]

    def test_drop_rejected(self, session_factory, project, sales_table):
        tool = make_tool(session_factory, project, sales_table)
        result = tool._execute_sync({"sql": f'DROP TABLE "{sales_table.pg_table_name}"'})
        assert "error" in result
        assert "SELECT" in result["error"]

    def test_alter_rejected(self, session_factory, project, sales_table):
        tool = make_tool(session_factory, project, sales_table)
        result = tool._execute_sync(
            {"sql": f'ALTER TABLE "{sales_table.pg_table_name}" ADD COLUMN x int'}
        )
        assert "error" in result
        assert "SELECT" in result["error"]

    def test_truncate_rejected(self, session_factory, project, sales_table):
        tool = make_tool(session_factory, project, sales_table)
        result = tool._execute_sync({"sql": f'TRUNCATE "{sales_table.pg_table_name}"'})
        assert "error" in result
        assert "SELECT" in result["error"]

    def test_app_table_users_rejected(self, session_factory, project):
        tool = make_tool(session_factory, project)
        result = tool._execute_sync({"sql": "SELECT * FROM users"})
        assert "error" in result
        assert "not accessible" in result["error"]

    def test_other_project_table_rejected(
        self, session_factory, project, sales_table, other_project_table
    ):
        tool = make_tool(session_factory, project, sales_table)
        result = tool._execute_sync({"sql": f'SELECT * FROM "{other_project_table.pg_table_name}"'})
        assert "error" in result
        assert "not accessible" in result["error"]

    def test_information_schema_rejected(self, session_factory, project):
        tool = make_tool(session_factory, project)
        result = tool._execute_sync({"sql": "SELECT * FROM information_schema.columns"})
        assert "error" in result
        assert "qualified" in result["error"].lower() or "not accessible" in result["error"]

    def test_pg_catalog_rejected(self, session_factory, project):
        tool = make_tool(session_factory, project)
        result = tool._execute_sync({"sql": "SELECT * FROM pg_catalog.pg_tables"})
        assert "error" in result
        assert "qualified" in result["error"].lower() or "not accessible" in result["error"]

    def test_pg_prefixed_table_rejected(self, session_factory, project):
        tool = make_tool(session_factory, project)
        result = tool._execute_sync({"sql": "SELECT * FROM pg_tables"})
        assert "error" in result
        assert "not accessible" in result["error"]

    def test_save_as_with_ddl_inside_rejected(self, session_factory, project, sales_table):
        tool = make_tool(session_factory, project, sales_table)
        result = tool._execute_sync(
            {
                "sql": f'CREATE TABLE sneak AS SELECT * FROM "{sales_table.pg_table_name}"',
                "save_as": "Sneak",
            }
        )
        assert "error" in result
        assert "SELECT" in result["error"]

    def test_select_into_rejected(self, session_factory, project, sales_table):
        tool = make_tool(session_factory, project, sales_table)
        result = tool._execute_sync(
            {"sql": (f'SELECT * INTO leaked FROM "{sales_table.pg_table_name}"')}
        )
        assert "error" in result
        assert "INTO" in result["error"] or "save_as" in result["error"]

    def test_pg_read_file_rejected(self, session_factory, project, sales_table):
        tool = make_tool(session_factory, project, sales_table)
        result = tool._execute_sync(
            {"sql": (f"SELECT pg_read_file('/etc/passwd') FROM \"{sales_table.pg_table_name}\"")}
        )
        assert "error" in result
        assert "pg_read_file" in result["error"]

    def test_pg_read_file_quoted_rejected(self, session_factory, project, sales_table):
        tool = make_tool(session_factory, project, sales_table)
        result = tool._execute_sync(
            {"sql": (f'SELECT "pg_read_file"(\'/etc/passwd\') FROM "{sales_table.pg_table_name}"')}
        )
        assert "error" in result
        assert "pg_read_file" in result["error"]

    def test_pg_read_file_uppercase_rejected(self, session_factory, project, sales_table):
        tool = make_tool(session_factory, project, sales_table)
        result = tool._execute_sync(
            {"sql": (f"SELECT PG_READ_FILE('/etc/passwd') FROM \"{sales_table.pg_table_name}\"")}
        )
        assert "error" in result
        assert "pg_read_file" in result["error"]

    def test_schema_qualified_function_rejected(self, session_factory, project, sales_table):
        tool = make_tool(session_factory, project, sales_table)
        result = tool._execute_sync(
            {
                "sql": (
                    "SELECT pg_catalog.pg_read_file('/etc/passwd') FROM "
                    f'"{sales_table.pg_table_name}"'
                )
            }
        )
        assert "error" in result
        assert "pg_read_file" in result["error"]

    def test_dblink_rejected(self, session_factory, project, sales_table):
        tool = make_tool(session_factory, project, sales_table)
        result = tool._execute_sync(
            {"sql": (f"SELECT dblink('host=x', 'SELECT 1') FROM \"{sales_table.pg_table_name}\"")}
        )
        assert "error" in result
        assert "dblink" in result["error"]

    def test_function_only_select_rejected(self, session_factory, project, sales_table):
        tool = make_tool(session_factory, project, sales_table)
        result = tool._execute_sync({"sql": "SELECT now()"})
        assert "error" in result
        assert "project data table" in result["error"]
