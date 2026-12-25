"""Prove all-null columns without discarding any present values."""

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from backend.core.tables.duckdb.arrow_nulls import (
    parquet_column_is_all_null,
    unify_schemas_with_nulls,
)


def test_missing_parquet_statistics_fall_back_to_bounded_value_scan(tmp_path) -> None:
    path = tmp_path / "rows.parquet"
    pq.write_table(
        pa.table({"reason": pa.array([None, None], type=pa.float64())}),
        path,
        write_statistics=False,
    )
    parquet = pq.ParquetFile(path)
    try:
        assert parquet_column_is_all_null(parquet, "reason")
    finally:
        parquet.close()


def test_two_all_null_types_keep_a_concrete_output_type() -> None:
    schemas = [pa.schema([("reason", pa.string())]), pa.schema([("reason", pa.float64())])]
    result = unify_schemas_with_nulls(schemas, lambda _i, _name: True)
    assert result.field("reason").type == pa.string()


def test_present_conflicting_values_remain_an_error() -> None:
    schemas = [pa.schema([("reason", pa.string())]), pa.schema([("reason", pa.float64())])]
    with pytest.raises(pa.ArrowTypeError, match="reason"):
        unify_schemas_with_nulls(schemas, lambda _i, _name: False)


def test_schema_correction_requires_complete_access_before_reading(monkeypatch) -> None:
    from types import SimpleNamespace

    from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
    from backend.core.tables.access.governor import CompleteCopyRefused, ReadGovernor
    from backend.core.tables.transactions import schema_reconcile

    table = SimpleNamespace(
        columns=[{"name": "reason", "type": "DOUBLE PRECISION"}], schema_overrides=None
    )
    monkeypatch.setattr(
        ReadGovernor,
        "for_complete_copy",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(CompleteCopyRefused("not complete")),
    )
    monkeypatch.setattr(
        schema_reconcile,
        "open_datatable_arrow_stream",
        lambda *_args, **_kwargs: pytest.fail("must not inspect storage without complete access"),
    )
    with principal_scope(AccessPrincipal("user", "limited")), pytest.raises(CompleteCopyRefused):
        schema_reconcile.reconcile_text_columns(None, table, {"reason"}, incoming_text=True)


def test_first_null_type_reconciliation_ignores_hidden_rows(tmp_path, monkeypatch) -> None:
    from contextlib import contextmanager
    from types import SimpleNamespace
    from uuid import uuid4

    from backend.core.tables.access.scope import ACCESS_TUPLE_COLUMN
    from backend.core.tables.duckdb import arrow_null_stream
    from backend.tests.support.table_access import viewer_governor

    secret = str(uuid4())
    paths = [tmp_path / "first.parquet", tmp_path / "second.parquet"]
    pq.write_table(pa.table({"reason": pa.array([None], type=pa.float64())}), paths[0])
    pq.write_table(pa.table({"reason": ["private"], ACCESS_TUPLE_COLUMN: [secret]}), paths[1])
    files = [SimpleNamespace(id=uuid4(), metadata_json={}) for _ in paths]

    @contextmanager
    def fake_parquet(_stream, index):
        with pq.ParquetFile(paths[index]) as parquet:
            yield parquet

    monkeypatch.setattr(arrow_null_stream, "_parquet", fake_parquet)
    original = pa.schema([("reason", pa.float64())])
    stream = SimpleNamespace(_data_files=files, _delete_positions={}, governor=viewer_governor())
    assert (
        arrow_null_stream.reconcile_null_first_schema(stream, original).field("reason").type
        == pa.float64()
    )
    stream.governor = viewer_governor(visible=[secret])
    assert (
        arrow_null_stream.reconcile_null_first_schema(stream, original).field("reason").type
        == pa.string()
    )


def test_first_null_type_reconciliation_ignores_deleted_values(tmp_path, monkeypatch) -> None:
    from contextlib import contextmanager
    from types import SimpleNamespace
    from uuid import uuid4

    from backend.core.tables.duckdb import arrow_null_stream
    from backend.tests.support.table_access import system_governor

    paths = [tmp_path / "first.parquet", tmp_path / "second.parquet"]
    pq.write_table(pa.table({"reason": pa.array([None], type=pa.float64())}), paths[0])
    pq.write_table(pa.table({"reason": ["deleted"]}), paths[1])
    files = [SimpleNamespace(id=uuid4(), metadata_json={}) for _ in paths]

    @contextmanager
    def fake_parquet(_stream, index):
        with pq.ParquetFile(paths[index]) as parquet:
            yield parquet

    monkeypatch.setattr(arrow_null_stream, "_parquet", fake_parquet)
    stream = SimpleNamespace(
        _data_files=files, _delete_positions={files[1].id: {0}}, governor=system_governor()
    )
    schema = pa.schema([("reason", pa.float64())])
    assert (
        arrow_null_stream.reconcile_null_first_schema(stream, schema).field("reason").type
        == pa.float64()
    )


def test_stream_masks_hidden_values_before_schema_conformance(tmp_path, monkeypatch) -> None:
    import shutil
    from contextlib import contextmanager
    from types import SimpleNamespace
    from uuid import uuid4

    from backend.core.tables.access.scope import ACCESS_TUPLE_COLUMN
    from backend.core.tables.duckdb import arrow_null_stream, arrow_stream
    from backend.models.tables.data_tables import STORAGE_FORMAT_NATIVE
    from backend.tests.support.table_access import viewer_governor

    secret = str(uuid4())
    paths = [tmp_path / "first.parquet", tmp_path / "second.parquet"]
    pq.write_table(pa.table({"reason": pa.array([None], type=pa.float64())}), paths[0])
    pq.write_table(
        pa.table({"reason": [None, "private"], ACCESS_TUPLE_COLUMN: [None, secret]}), paths[1]
    )
    files = [
        SimpleNamespace(
            id=uuid4(), content="data", row_count=n, parquet_object_key=str(path), metadata_json={}
        )
        for path, n in zip(paths, (1, 2), strict=True)
    ]
    table = SimpleNamespace(
        id=uuid4(),
        tenant_id=None,
        storage_format=STORAGE_FORMAT_NATIVE,
        columns=[{"name": "reason", "type": "DOUBLE PRECISION"}],
    )

    def fetch(key, destination):
        shutil.copyfile(key, destination)
        return destination.stat().st_size

    @contextmanager
    def fake_parquet(_stream, index):
        with pq.ParquetFile(paths[index]) as parquet:
            yield parquet

    monkeypatch.setattr(arrow_null_stream, "_parquet", fake_parquet)
    monkeypatch.setattr(arrow_stream, "_resolve_active_files", lambda *_args: files)
    monkeypatch.setattr(arrow_stream, "_load_delete_positions", lambda _files: {})
    monkeypatch.setattr("backend.core.tables.storage.parquet.fetch_parquet_blob_to_path", fetch)
    with arrow_stream._open_datatable_arrow_stream(
        SimpleNamespace(), table, scratch_dir=tmp_path, governor=viewer_governor()
    ) as stream:
        assert [row for batch in stream.iter_batches() for row in batch.to_pylist()] == [
            {"reason": None},
            {"reason": None},
        ]
    with arrow_stream._open_datatable_arrow_stream(
        SimpleNamespace(), table, scratch_dir=tmp_path, governor=viewer_governor(visible=[secret])
    ) as stream:
        assert [row for batch in stream.iter_batches() for row in batch.to_pylist()] == [
            {"reason": None},
            {"reason": None},
            {"reason": "private"},
        ]


def test_governed_export_ignores_hidden_column_and_row_types(tmp_path, monkeypatch) -> None:
    import shutil
    from types import SimpleNamespace
    from uuid import uuid4

    from backend.core.tables.access.scope import ACCESS_TUPLE_COLUMN
    from backend.core.tables.duckdb.merge import merge_data_files_to_parquet
    from backend.tests.support.table_access import viewer_governor

    secret = str(uuid4())
    paths = [tmp_path / "first.parquet", tmp_path / "second.parquet"]
    pq.write_table(
        pa.table({"reason": pa.array([None], type=pa.float64()), "hidden": [1.0]}), paths[0]
    )
    pq.write_table(
        pa.table(
            {"reason": [None, "private"], "hidden": ["x", "y"], ACCESS_TUPLE_COLUMN: [None, secret]}
        ),
        paths[1],
    )
    files = [
        SimpleNamespace(id=uuid4(), row_count=n, parquet_object_key=str(path), metadata_json={})
        for path, n in zip(paths, (1, 2), strict=True)
    ]
    monkeypatch.setattr(
        "backend.core.tables.storage.parquet.fetch_parquet_blob_to_path", shutil.copyfile
    )
    output = tmp_path / "export.parquet"
    merge_data_files_to_parquet(
        files, {}, output, scratch_dir=tmp_path, governor=viewer_governor(hidden={"hidden"})
    )
    result = pq.read_table(output)
    assert result.to_pylist() == [{"reason": None}, {"reason": None}]
    assert result.schema.field("reason").type == pa.float64()


def test_compaction_ignores_deleted_values_when_reconciling_types(tmp_path, monkeypatch) -> None:
    import shutil
    from types import SimpleNamespace
    from uuid import uuid4

    from backend.core.tables.duckdb.merge import merge_data_files_to_parquet

    paths = [tmp_path / "first.parquet", tmp_path / "second.parquet"]
    pq.write_table(pa.table({"reason": pa.array([None], type=pa.float64())}), paths[0])
    pq.write_table(pa.table({"reason": ["deleted"]}), paths[1])
    files = [
        SimpleNamespace(id=uuid4(), row_count=1, parquet_object_key=str(path), metadata_json={})
        for path in paths
    ]
    monkeypatch.setattr(
        "backend.core.tables.storage.parquet.fetch_parquet_blob_to_path", shutil.copyfile
    )
    output = tmp_path / "compacted.parquet"
    merge_data_files_to_parquet(files, {files[1].id: {0}}, output, scratch_dir=tmp_path)
    result = pq.read_table(output)
    assert result.to_pylist() == [{"reason": None}]
    assert result.schema.field("reason").type == pa.float64()
