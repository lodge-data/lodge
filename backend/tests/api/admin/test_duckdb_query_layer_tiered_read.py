"""Error taxonomy and tiered-read tests for the DuckDB query layer."""

from __future__ import annotations

import pandas as pd
import pytest
from sqlmodel import Session

from backend.core.tables.duckdb import (
    BlobUnavailableError,
    DuckDBQueryError,
    NoLiveTransactionError,
    QueryExecutionError,
    query_datatable,
)
from backend.core.tables.storage.tiered_read import read_rows
from backend.models.projects.projects import Project
from backend.tests.api.admin.duckdb_query_layer_test_helpers import ingest

pytestmark = pytest.mark.integration


class TestErrorTaxonomy:
    def test_bad_sql_raises_query_execution_error(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        data_table = ingest(db_session, project, pd.DataFrame({"x": [1]}), "duckdb_bad_sql")
        db_session.refresh(data_table)
        with pytest.raises(QueryExecutionError):
            query_datatable(db_session, data_table, "SELECT nonexistent_col FROM dt")

    def test_query_execution_error_is_a_duckdb_query_error(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        data_table = ingest(db_session, project, pd.DataFrame({"x": [1]}), "duckdb_hier")
        db_session.refresh(data_table)
        with pytest.raises(DuckDBQueryError):
            query_datatable(db_session, data_table, "SELECT garbage FROM dt")
        assert issubclass(BlobUnavailableError, DuckDBQueryError)
        assert issubclass(NoLiveTransactionError, DuckDBQueryError)
        assert issubclass(QueryExecutionError, DuckDBQueryError)


class TestTieredReadPrefersTransaction:
    def test_tiered_read_serves_from_transaction(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        data_table = ingest(db_session, project, pd.DataFrame({"x": [11, 22, 33]}), "tiered_tx")
        db_session.refresh(data_table)

        result = read_rows(db_session, data_table)
        assert result.source == "transaction"
        assert sorted(row["x"] for row in result.rows) == [11, 22, 33]

    def test_tiered_read_propagates_non_storage_errors(
        self,
        db_session: Session,
        project: Project,
        monkeypatch,
    ) -> None:
        data_table = ingest(db_session, project, pd.DataFrame({"x": [1]}), "tiered_propagate")
        db_session.refresh(data_table)

        import backend.core.tables.storage.row_read as row_read_module

        def _raise_runtime_error(*args, **kwargs):
            raise RuntimeError("simulated reader bug")

        monkeypatch.setattr(row_read_module, "read_datatable_arrow", _raise_runtime_error)

        with pytest.raises(RuntimeError):
            read_rows(db_session, data_table)
