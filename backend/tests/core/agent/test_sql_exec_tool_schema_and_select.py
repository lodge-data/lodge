"""Schema, SELECT, and save-as coverage for ExecProjectSqlTool."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import select

from backend.models.assets.edges import AssetEdge
from backend.models.tables.data_tables import DataTable
from backend.tests.core.agent.sql_exec_tool_test_helpers import make_tool

pytestmark = pytest.mark.integration


class TestSchema:
    def test_name_is_exec_project_sql(self, session_factory, project):
        tool = make_tool(session_factory, project)
        assert tool.name() == "exec_project_sql"

    def test_schema_mentions_available_tables(self, session_factory, project, sales_table):
        tool = make_tool(session_factory, project, sales_table)
        schema = tool.schema()
        desc = schema["description"]
        assert sales_table.pg_table_name in desc
        assert "save_as" in schema["parameters"]["properties"]
        assert schema["parameters"]["required"] == ["sql"]


class TestSelectHappyPath:
    def test_select_returns_rows(self, session_factory, project, sales_table):
        tool = make_tool(session_factory, project, sales_table)
        result = tool._execute_sync(
            {"sql": f'SELECT id, product FROM "{sales_table.pg_table_name}" ORDER BY id'}
        )
        assert "error" not in result, result
        assert result["row_count"] == 4
        assert result["truncated"] is False
        assert result["rows"][0] == {"id": 1, "product": "widget"}
        col_names = [c["name"] for c in result["columns"]]
        assert col_names == ["id", "product"]
        assert result["source_refs"] == [
            {
                "kind": "datatable",
                "id": str(sales_table.id),
                "locator": None,
                "label": "Sales",
                "edge_type": "cites",
            }
        ]

    def test_join_across_two_project_tables(
        self, session_factory, project, sales_table, people_table
    ):
        tool = make_tool(session_factory, project, sales_table, people_table)
        sql = (
            f'SELECT s.product, p.name FROM "{sales_table.pg_table_name}" s '
            f'JOIN "{people_table.pg_table_name}" p ON s.id = p.id '
            "ORDER BY s.id"
        )
        result = tool._execute_sync({"sql": sql})
        assert "error" not in result, result
        assert result["row_count"] == 2
        assert result["rows"][0] == {"product": "widget", "name": "Alice"}

    def test_cte_query(self, session_factory, project, sales_table):
        tool = make_tool(session_factory, project, sales_table)
        sql = (
            f"WITH totals AS (SELECT product, SUM(amount) AS total "
            f'FROM "{sales_table.pg_table_name}" GROUP BY product) '
            "SELECT product, total FROM totals ORDER BY total"
        )
        result = tool._execute_sync({"sql": sql})
        assert "error" not in result, result
        assert result["row_count"] == 3


class TestSaveAs:
    def test_save_as_registers_new_datatable(
        self, session_factory, project, sales_table, db_session
    ):
        tool = make_tool(session_factory, project, sales_table)
        sql = (
            f'SELECT product, SUM(amount) AS total FROM "{sales_table.pg_table_name}" '
            "GROUP BY product"
        )
        result = tool._execute_sync({"sql": sql, "save_as": "Totals by product"})
        assert "error" not in result, result
        assert result["pg_table_name"].startswith("data_")
        assert result["row_count"] == 3
        col_names = [c["name"] for c in result["columns"]]
        assert "product" in col_names and "total" in col_names
        assert {
            (ref["kind"], ref["id"], ref["label"], ref["edge_type"])
            for ref in result["source_refs"]
        } == {
            ("datatable", str(sales_table.id), "Sales", "cites"),
            ("datatable", result["table_id"], "Totals by product", "cites"),
        }

        table_id = result["table_id"]
        dt = db_session.get(DataTable, uuid.UUID(table_id))
        assert dt is not None
        assert dt.project_id == project.id
        db_session.expire_all()
        lineage_edges = db_session.scalars(
            select(AssetEdge)
            .where(AssetEdge.upstream_id == sales_table.id)
            .where(AssetEdge.downstream_id == dt.id)
            .where(AssetEdge.edge_type == "derived_from")
        ).all()
        assert len(lineage_edges) == 1
        assert lineage_edges[0].upstream_kind == "datatable"
        assert lineage_edges[0].downstream_kind == "datatable"
        assert lineage_edges[0].edge_metadata["source"] == "exec_project_sql"

        new_meta_tool = make_tool(session_factory, project, sales_table, dt)
        result2 = new_meta_tool._execute_sync(
            {"sql": f'SELECT COUNT(*) AS n FROM "{dt.pg_table_name}"'}
        )
        assert "error" not in result2, result2
        assert result2["rows"][0]["n"] == 3

    def test_save_as_records_lineage_for_all_source_tables(
        self,
        session_factory,
        project,
        sales_table,
        people_table,
        db_session,
    ):
        tool = make_tool(session_factory, project, sales_table, people_table)
        sql = (
            f'SELECT s.product, p.name FROM "{sales_table.pg_table_name}" s '
            f'JOIN "{people_table.pg_table_name}" p ON s.id = p.id '
            "ORDER BY s.id"
        )
        result = tool._execute_sync({"sql": sql, "save_as": "Sales people"})
        assert "error" not in result, result

        output_id = uuid.UUID(result["table_id"])
        db_session.expire_all()
        lineage_edges = db_session.scalars(
            select(AssetEdge)
            .where(AssetEdge.downstream_id == output_id)
            .where(AssetEdge.edge_type == "derived_from")
        ).all()
        assert {
            edge.upstream_id for edge in lineage_edges if edge.upstream_kind == "datatable"
        } == {sales_table.id, people_table.id}
