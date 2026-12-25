"""Security and bind parsing tests for the DuckDB query layer."""

from __future__ import annotations

import pandas as pd
import pytest
from sqlmodel import Session

from backend.core.tables.duckdb import (
    DuckDBQueryError,
    QueryExecutionError,
    named_to_positional_binds,
    query_datatable,
)
from backend.models.projects.projects import Project
from backend.tests.api.admin.duckdb_query_layer_test_helpers import ingest

pytestmark = pytest.mark.integration


class TestExternalAccessDisabled:
    def test_csv_read_blocked(self, db_session: Session, project: Project, tmp_path) -> None:
        data_table = ingest(db_session, project, pd.DataFrame({"x": [1]}), "duckdb_csv")
        db_session.refresh(data_table)
        secret = tmp_path / "secret.csv"
        secret.write_text("hidden\n42\n")
        with pytest.raises(DuckDBQueryError):
            query_datatable(db_session, data_table, f"SELECT * FROM read_csv_auto('{secret}')")

    def test_json_read_blocked(self, db_session: Session, project: Project, tmp_path) -> None:
        data_table = ingest(db_session, project, pd.DataFrame({"x": [1]}), "duckdb_json")
        db_session.refresh(data_table)
        secret = tmp_path / "secret.json"
        secret.write_text('{"hidden": 42}\n')
        with pytest.raises(DuckDBQueryError):
            query_datatable(db_session, data_table, f"SELECT * FROM read_json_auto('{secret}')")

    def test_parquet_read_blocked(self, db_session: Session, project: Project, tmp_path) -> None:
        data_table = ingest(db_session, project, pd.DataFrame({"x": [1]}), "duckdb_pq")
        db_session.refresh(data_table)
        secret_pq = tmp_path / "secret.parquet"
        pd.DataFrame({"hidden": [42]}).to_parquet(secret_pq)
        with pytest.raises(DuckDBQueryError):
            query_datatable(db_session, data_table, f"SELECT * FROM read_parquet('{secret_pq}')")

    def test_attach_blocked(self, db_session: Session, project: Project, tmp_path) -> None:
        data_table = ingest(db_session, project, pd.DataFrame({"x": [1]}), "duckdb_attach")
        db_session.refresh(data_table)
        secret_db = tmp_path / "secret.db"
        secret_db.write_bytes(b"")
        with pytest.raises(DuckDBQueryError):
            query_datatable(db_session, data_table, f"ATTACH '{secret_db}' AS sneaky")

    def test_http_read_blocked(self, db_session: Session, project: Project) -> None:
        data_table = ingest(db_session, project, pd.DataFrame({"x": [1]}), "duckdb_http")
        db_session.refresh(data_table)
        with pytest.raises(DuckDBQueryError):
            query_datatable(
                db_session,
                data_table,
                "SELECT * FROM read_csv_auto('http://example.invalid/x.csv')",
            )

    def test_legitimate_query_still_works_after_lockdown(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        data_table = ingest(db_session, project, pd.DataFrame({"x": [1, 2, 3]}), "duckdb_post_lock")
        db_session.refresh(data_table)
        result = query_datatable(db_session, data_table, "SELECT count(*) AS c FROM dt")
        assert result.rows[0]["c"] == 3


class TestNamedToPositionalBinds:
    def test_translates_named_to_positional(self) -> None:
        sql, params = named_to_positional_binds(
            "SELECT * FROM t WHERE a = :foo AND b = :bar", {"foo": 1, "bar": 2}
        )
        assert sql == "SELECT * FROM t WHERE a = ? AND b = ?"
        assert params == [1, 2]

    def test_repeated_name_produces_repeated_param(self) -> None:
        sql, params = named_to_positional_binds("SELECT * FROM t WHERE a = :x OR b = :x", {"x": 5})
        assert sql == "SELECT * FROM t WHERE a = ? OR b = ?"
        assert params == [5, 5]

    def test_missing_bind_raises_keyerror(self) -> None:
        with pytest.raises(KeyError):
            named_to_positional_binds("SELECT :missing", {})

    def test_colon_inside_single_quoted_literal_left_alone(self) -> None:
        sql, params = named_to_positional_binds("SELECT INTERVAL '1:30:00', :limit", {"limit": 10})
        assert sql == "SELECT INTERVAL '1:30:00', ?"
        assert params == [10]

    def test_colon_inside_double_quoted_identifier_left_alone(self) -> None:
        sql, params = named_to_positional_binds('SELECT "col:weird" FROM t WHERE x = :v', {"v": 1})
        assert sql == 'SELECT "col:weird" FROM t WHERE x = ?'
        assert params == [1]

    def test_doubled_quote_escape_inside_literal(self) -> None:
        sql, params = named_to_positional_binds("SELECT 'it''s :ok', :real", {"real": 99})
        assert sql == "SELECT 'it''s :ok', ?"
        assert params == [99]


class TestRegisteredTablesAreReadOnly:
    def test_insert_into_registered_table_rejected(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        data_table = ingest(db_session, project, pd.DataFrame({"x": [1]}), "duckdb_insert")
        db_session.refresh(data_table)
        with pytest.raises(QueryExecutionError):
            query_datatable(db_session, data_table, "INSERT INTO dt VALUES (99)")

    def test_update_against_registered_table_rejected(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        data_table = ingest(db_session, project, pd.DataFrame({"x": [1]}), "duckdb_update")
        db_session.refresh(data_table)
        with pytest.raises(QueryExecutionError):
            query_datatable(db_session, data_table, "UPDATE dt SET x = 999")

    def test_delete_from_registered_table_rejected(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        data_table = ingest(db_session, project, pd.DataFrame({"x": [1]}), "duckdb_delete")
        db_session.refresh(data_table)
        with pytest.raises(QueryExecutionError):
            query_datatable(db_session, data_table, "DELETE FROM dt")
