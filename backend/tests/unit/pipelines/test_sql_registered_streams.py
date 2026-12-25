"""Real DuckDB integration for bounded, complete, repeatable input staging."""

from pathlib import Path

import pyarrow as pa
import pytest

from backend.core.tables.duckdb.registered import query_registered_arrow_inputs
from backend.core.tables.duckdb.types import QueryExecutionError
from backend.tests.support.table_access import system_governor


def test_stream_is_consumed_before_next_input_and_can_be_joined_twice():
    consumed = []

    def batches():
        for i in range(100):
            consumed.append(i)
            yield pa.record_batch({"id": range(i * 100, (i + 1) * 100)})

    def inputs():
        with pa.RecordBatchReader.from_batches(
            pa.schema([("id", pa.int64())]), batches()
        ) as reader:
            yield "source", reader
            assert len(consumed) == 100
        yield "factor", pa.table({"n": [2]})

    result = query_registered_arrow_inputs(
        "SELECT count(*) n, sum(a.id * factor.n) total FROM source a "
        "JOIN source b ON a.id=b.id CROSS JOIN factor",
        inputs(),
    ).to_pylist()
    assert result == [{"n": 10000, "total": 99990000}]


def test_connection_has_fixed_budget_and_private_disk_storage_is_cleaned():
    result = query_registered_arrow_inputs(
        "SELECT current_setting('memory_limit') memory, current_setting('threads') threads, "
        "(SELECT path FROM duckdb_databases() WHERE NOT internal) path FROM src",
        [("src", pa.table({"id": [1]}))],
    ).to_pylist()[0]
    assert result["memory"] == "488.2 MiB"
    assert result["threads"] == 1
    assert result["path"].endswith("inputs.duckdb")
    assert not Path(result["path"]).parent.exists()


def test_external_files_are_blocked_after_staging(tmp_path):
    secret = tmp_path / "private.csv"
    secret.write_text("secret\nprivate-value\n")
    with pytest.raises(QueryExecutionError, match="PermissionException"):
        query_registered_arrow_inputs(
            "SELECT * FROM read_csv_auto(?)",
            [("src", pa.table({"id": [1]}))],
            params=[str(secret)],
        )


def test_source_failure_cleans_scratch_and_never_returns_partial_output(monkeypatch, tmp_path):
    from tempfile import TemporaryDirectory

    from backend.core.tables.duckdb import registered

    monkeypatch.setattr(
        registered,
        "TemporaryDirectory",
        lambda **kwargs: TemporaryDirectory(dir=tmp_path, **kwargs),
    )

    def inputs():
        yield "first", pa.table({"id": [1]})
        raise RuntimeError("second input unavailable")

    with pytest.raises(RuntimeError, match="second input unavailable"):
        query_registered_arrow_inputs("SELECT * FROM first", inputs())
    assert list(tmp_path.iterdir()) == []


def test_case_insensitive_alias_collision_is_rejected():
    with pytest.raises(QueryExecutionError, match="Duplicate registered input"):
        query_registered_arrow_inputs(
            "SELECT * FROM src", [("src", pa.table({"id": [1]})), ("SRC", pa.table({"id": [2]}))]
        )


def test_empty_source_retains_only_selected_columns(monkeypatch):
    from contextlib import contextmanager
    from types import SimpleNamespace

    from backend.core.tables.duckdb.arrow_stream import DataTableArrowStream
    from backend.core.transforms.sql import stream_inputs

    empty = pa.table(
        {"id": pa.array([], type=pa.int64()), "unused": pa.array([], type=pa.string())}
    )

    @contextmanager
    def source(*args, **kwargs):
        yield DataTableArrowStream(
            governor=system_governor(),
            spilled=[],
            delete_positions={},
            schema=empty.schema,
            column_names=empty.column_names,
            live_row_count=0,
            materialized=empty,
        )

    monkeypatch.setattr(stream_inputs, "open_datatable_arrow_stream", source)
    with stream_inputs.stream_sql_input(
        None, SimpleNamespace(), name="src", transaction_id=None, columns=["ID"]
    ) as reader:
        result = query_registered_arrow_inputs("SELECT * FROM src", [("src", reader)])
    assert result.num_rows == 0
    assert result.column_names == ["id"]


def test_authenticated_generator_keeps_the_callers_principal_and_thread():
    from contextvars import ContextVar
    from threading import get_ident

    principal = ContextVar("sql_test_reader", default=None)
    token = principal.set("current-reader")
    caller_thread = get_ident()

    def batches():
        assert principal.get() == "current-reader"
        assert get_ident() == caller_thread
        yield pa.record_batch({"id": [1, 2]})

    try:
        reader = pa.RecordBatchReader.from_batches(pa.schema([("id", pa.int64())]), batches())
        result = query_registered_arrow_inputs("SELECT sum(id) total FROM src", [("src", reader)])
        assert result.to_pylist() == [{"total": 3}]
    finally:
        principal.reset(token)
