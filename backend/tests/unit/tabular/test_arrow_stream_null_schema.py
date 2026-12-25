"""Null-only source files must not erase a declared scalar schema."""

import shutil
import uuid
from datetime import datetime
from types import SimpleNamespace

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from backend.core.tables.duckdb import arrow_stream
from backend.core.tables.duckdb.arrow_schema import _merge_declared_and_footer_schema
from backend.models.tables.data_tables import STORAGE_FORMAT_NATIVE
from backend.tests.support.table_access import system_governor


@pytest.mark.parametrize("columns", [None, ["value"], ["count", "value"]])
def test_all_null_first_file_preserves_declared_types_for_later_values(
    tmp_path, monkeypatch, columns
) -> None:
    tables = [
        pa.table({"value": [None], "count": [None]}),
        pa.table({"value": ["retained text"], "count": [42]}),
    ]
    files = []
    for index, table in enumerate(tables):
        source = tmp_path / f"nullable-{index}.parquet"
        pq.write_table(table, source)
        files.append(
            SimpleNamespace(
                id=uuid.uuid4(),
                content="data",
                row_count=1,
                parquet_object_key=f"nullable-{index}",
                source=str(source),
            )
        )
    fetched = []

    def fetch(key, destination):
        fetched.append(key)
        source = next(file.source for file in files if file.parquet_object_key == key)
        shutil.copyfile(source, destination)
        return destination.stat().st_size

    datatable = SimpleNamespace(
        id=uuid.uuid4(), tenant_id=None, storage_format=STORAGE_FORMAT_NATIVE
    )
    datatable.columns = [{"name": "value", "type": "TEXT"}, {"name": "count", "type": "BIGINT"}]
    monkeypatch.setattr(arrow_stream, "_resolve_active_files", lambda *_args: files)
    monkeypatch.setattr(arrow_stream, "_load_delete_positions", lambda _files: {})
    monkeypatch.setattr("backend.core.tables.storage.parquet.fetch_parquet_blob_to_path", fetch)
    with arrow_stream._open_datatable_arrow_stream(
        SimpleNamespace(), datatable, scratch_dir=tmp_path, governor=system_governor()
    ) as stream:
        assert stream.schema.field("value").type == pa.string()
        assert stream.schema.field("count").type == pa.int64()
        selected = columns or ["value", "count"]
        expected = [
            {key: row[key] for key in selected}
            for row in [{"value": None, "count": None}, {"value": "retained text", "count": 42}]
        ]
        for _ in range(2):
            batches = list(stream.iter_batches(columns=columns))
            assert [row for batch in batches for row in batch.to_pylist()] == expected
            assert all(batch.schema == batches[0].schema for batch in batches)
        assert fetched == ["nullable-0", "nullable-1"]


@pytest.mark.parametrize("zone", [None, "UTC", "America/Chicago"])
@pytest.mark.parametrize("unit", ["us", "ns"])
def test_stream_preserves_persisted_timestamp_semantics(tmp_path, monkeypatch, zone, unit):
    values = pa.array([datetime(2025, 1, 2, 3, 4, 5), None], type=pa.timestamp(unit, tz=zone))
    table = pa.table({"observed_at": values})
    source = tmp_path / "timestamps.parquet"
    pq.write_table(table, source)
    file = SimpleNamespace(
        id=uuid.uuid4(), content="data", row_count=2, parquet_object_key="timestamps"
    )
    datatable = SimpleNamespace(
        id=uuid.uuid4(),
        tenant_id=None,
        storage_format=STORAGE_FORMAT_NATIVE,
        columns=[{"name": "observed_at", "type": "TIMESTAMP"}],
    )

    def fetch(key, destination):
        assert key == "timestamps"
        shutil.copyfile(source, destination)
        return destination.stat().st_size

    monkeypatch.setattr(arrow_stream, "_resolve_active_files", lambda *_args: [file])
    monkeypatch.setattr(arrow_stream, "_load_delete_positions", lambda _files: {})
    monkeypatch.setattr("backend.core.tables.storage.parquet.fetch_parquet_blob_to_path", fetch)
    with arrow_stream._open_datatable_arrow_stream(
        SimpleNamespace(), datatable, scratch_dir=tmp_path, governor=system_governor()
    ) as stream:
        assert stream.schema == table.schema
        result = pa.concat_tables(list(stream.iter_batches()))
        assert result.equals(table)


def test_text_list_whose_first_file_holds_only_empty_lists_reads_later_values(
    tmp_path, monkeypatch
) -> None:
    # Scoreboard Cards' roster table: every ``tournamentids`` list in the first
    # file was empty, its footer said ``list<null>``, and the next file's
    # ``list<int64>`` could not be cast to it.
    tables = [pa.table({"ids": [[], []]}), pa.table({"ids": [[7, 8], None]})]
    files = []
    for index, table in enumerate(tables):
        source = tmp_path / f"lists-{index}.parquet"
        pq.write_table(table, source)
        files.append(
            SimpleNamespace(
                id=uuid.uuid4(),
                content="data",
                row_count=2,
                parquet_object_key=f"lists-{index}",
                source=str(source),
            )
        )

    def fetch(key, destination):
        source = next(file.source for file in files if file.parquet_object_key == key)
        shutil.copyfile(source, destination)
        return destination.stat().st_size

    datatable = SimpleNamespace(
        id=uuid.uuid4(),
        tenant_id=None,
        storage_format=STORAGE_FORMAT_NATIVE,
        columns=[{"name": "ids", "type": "TEXT"}],
    )
    monkeypatch.setattr(arrow_stream, "_resolve_active_files", lambda *_args: files)
    monkeypatch.setattr(arrow_stream, "_load_delete_positions", lambda _files: {})
    monkeypatch.setattr("backend.core.tables.storage.parquet.fetch_parquet_blob_to_path", fetch)

    with arrow_stream._open_datatable_arrow_stream(
        SimpleNamespace(), datatable, scratch_dir=tmp_path, governor=system_governor()
    ) as stream:
        rows = [row for batch in stream.iter_batches() for row in batch.to_pylist()]

    assert stream.schema.field("ids").type == pa.list_(pa.string())
    assert rows == [{"ids": []}, {"ids": []}, {"ids": ["7", "8"]}, {"ids": None}]


@pytest.mark.parametrize(
    ("footer_type", "expected"),
    [
        (pa.list_(pa.null()), pa.list_(pa.string())),
        (pa.large_list(pa.null()), pa.large_list(pa.string())),
        (pa.list_(pa.null(), 2), pa.list_(pa.string(), 2)),
        (
            pa.struct([("a", pa.null()), ("b", pa.int64())]),
            pa.struct([("a", pa.string()), ("b", pa.int64())]),
        ),
        (pa.map_(pa.string(), pa.null()), pa.map_(pa.string(), pa.string())),
        (pa.list_(pa.struct([("a", pa.null())])), pa.list_(pa.struct([("a", pa.string())]))),
        (pa.list_(pa.int64()), pa.list_(pa.int64())),
    ],
)
def test_untyped_parts_of_nested_footer_types_become_text(footer_type, expected) -> None:
    footer = pa.schema([pa.field("declared", footer_type), pa.field("undeclared", footer_type)])
    declared = pa.schema([pa.field("declared", pa.string())])

    merged = _merge_declared_and_footer_schema(declared, footer)

    assert merged.field("declared").type == expected
    assert merged.field("undeclared").type == expected


def test_declared_scalar_keeps_its_type_over_an_all_null_footer() -> None:
    declared = pa.schema([pa.field("count", pa.int64())])
    footer = pa.schema([pa.field("count", pa.null())])

    assert _merge_declared_and_footer_schema(declared, footer).field("count").type == pa.int64()
