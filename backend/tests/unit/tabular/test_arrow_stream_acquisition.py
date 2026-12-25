from __future__ import annotations

import shutil
import threading
import time
import uuid
from types import SimpleNamespace

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from backend.core.middleware.tenant_context import get_tenant_id, tenant_scope
from backend.core.tables.duckdb import arrow_stream
from backend.core.tables.duckdb.arrow_acquisition import physical_offset_for_live_offset
from backend.core.tables.duckdb.types import BlobUnavailableError
from backend.models.tables.data_tables import STORAGE_FORMAT_NATIVE
from backend.tests.support.table_access import system_governor, viewer_governor


def test_delete_vector_offset_translation_preserves_logical_row_numbering() -> None:
    # Physical rows 2 and 5 are deleted; live row offset 5 begins at physical 7.
    assert physical_offset_for_live_offset(5, row_count=10, deletes={2, 5}) == 7


def _file(name: str, row_count: int, source: str) -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid.uuid4(),
        content="data",
        row_count=row_count,
        parquet_object_key=name,
        source=source,
    )


def _native_datatable() -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid.uuid4(),
        tenant_id=None,
        storage_format=STORAGE_FORMAT_NATIVE,
        columns=[{"name": "id", "type": "BIGINT"}],
    )


def test_open_stream_primes_one_file_and_rereads_without_redownload(tmp_path, monkeypatch) -> None:
    files = []
    for index in range(4):
        source = tmp_path / f"source-{index}.parquet"
        pq.write_table(pa.table({"id": [index]}), source)
        files.append(_file(f"object-{index}", 1, str(source)))

    downloaded: list[str] = []

    def fetch(key: str, destination) -> int:
        downloaded.append(key)
        source = next(file.source for file in files if file.parquet_object_key == key)
        shutil.copyfile(source, destination)
        return destination.stat().st_size

    datatable = _native_datatable()
    metrics: dict[str, float] = {}
    monkeypatch.setattr(arrow_stream, "_resolve_active_files", lambda *_args: files)
    monkeypatch.setattr(arrow_stream, "_load_delete_positions", lambda _files: {})
    monkeypatch.setattr("backend.core.tables.storage.parquet.fetch_parquet_blob_to_path", fetch)

    with arrow_stream._open_datatable_arrow_stream(
        SimpleNamespace(),
        datatable,
        scratch_dir=tmp_path,
        source_metrics=metrics,
        governor=system_governor(),
    ) as stream:
        assert downloaded == ["object-0"]
        batches = stream.iter_batches(max_batch_rows=1)
        assert next(batches).to_pylist() == [{"id": 0}]
        # The first batch is observable before any later file acquisition.
        assert downloaded == ["object-0"]
        rows = [row for batch in batches for row in batch.to_pylist()]
        assert rows == [{"id": 1}, {"id": 2}, {"id": 3}]
        # Prefetches run concurrently; completion order is not row order.
        assert sorted(downloaded) == [f"object-{index}" for index in range(4)]

        # The pinned local snapshot is re-readable and does not reacquire data.
        assert [row for batch in stream.iter_batches() for row in batch.to_pylist()] == [
            {"id": index} for index in range(4)
        ]
        assert sorted(downloaded) == [f"object-{index}" for index in range(4)]
    assert metrics["file_count"] == 4
    assert metrics["compressed_bytes_fetched"] == sum(
        source.stat().st_size
        for source in (tmp_path / f"source-{index}.parquet" for index in range(4))
    )
    assert metrics["decode_rows"] == 8
    assert metrics["scratch_active_bytes"] == 0
    assert metrics["scratch_peak_bytes"] > 0


def test_open_stream_prefetches_at_most_two_later_files(tmp_path, monkeypatch) -> None:
    files = []
    for index in range(8):
        source = tmp_path / f"source-{index}.parquet"
        pq.write_table(pa.table({"id": [index, index]}), source)
        files.append(_file(f"object-{index}", 2, str(source)))
    active = 0
    peak = 0

    def fetch(key: str, destination) -> int:
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        try:
            source = next(file.source for file in files if file.parquet_object_key == key)
            shutil.copyfile(source, destination)
            return destination.stat().st_size
        finally:
            active -= 1

    datatable = _native_datatable()
    monkeypatch.setattr(arrow_stream, "_resolve_active_files", lambda *_args: files)
    monkeypatch.setattr(arrow_stream, "_load_delete_positions", lambda _files: {})
    monkeypatch.setattr("backend.core.tables.storage.parquet.fetch_parquet_blob_to_path", fetch)

    with arrow_stream._open_datatable_arrow_stream(
        SimpleNamespace(), datatable, scratch_dir=tmp_path, governor=system_governor()
    ) as stream:
        first = stream.iter_batches(max_batch_rows=1)
        assert next(first).to_pylist() == [{"id": 0}]
        first.close()
        # Priming is synchronous; later work is bounded by the two-worker
        # prefetch pool.
        assert peak == 1
        list(stream.iter_batches(max_batch_rows=1))
    assert peak <= 2


def test_parallel_prefetch_propagates_isolated_tenant_contexts(tmp_path) -> None:
    tenant_id = uuid.uuid4()
    worker_scopes = {"object-1": uuid.uuid4(), "object-2": uuid.uuid4()}
    sources = []
    for index in range(3):
        source = tmp_path / f"tenant-source-{index}.parquet"
        pq.write_table(pa.table({"id": [index]}), source)
        sources.append(_file(f"object-{index}", 1, str(source)))

    inherited: dict[str, uuid.UUID | None] = {}
    isolated: dict[str, uuid.UUID | None] = {}
    concurrent_prefetch = threading.Barrier(2)

    def fetch(key: str, destination) -> int:
        inherited[key] = get_tenant_id()
        if key in worker_scopes:
            with tenant_scope(worker_scopes[key]):
                concurrent_prefetch.wait(timeout=5)
                isolated[key] = get_tenant_id()
        source = next(file.source for file in sources if file.parquet_object_key == key)
        shutil.copyfile(source, destination)
        return destination.stat().st_size

    scratch = tmp_path / "tenant-scratch"
    scratch.mkdir()
    stream = arrow_stream.DataTableArrowStream(
        governor=system_governor(),
        spilled=[],
        delete_positions={},
        schema=pa.schema([pa.field("id", pa.int64())]),
        column_names=["id"],
        live_row_count=3,
        data_files=sources,
        scratch_path=scratch,
        fetch_file=fetch,
        cleanup=lambda: shutil.rmtree(scratch),
    )
    try:
        with tenant_scope(tenant_id):
            stream.prime()
            rows = [
                row for batch in stream.iter_batches(max_batch_rows=1) for row in batch.to_pylist()
            ]
        assert rows == [{"id": 0}, {"id": 1}, {"id": 2}]
        assert inherited == {
            "object-0": tenant_id,
            "object-1": tenant_id,
            "object-2": tenant_id,
        }
        assert isolated == worker_scopes
        assert get_tenant_id() is None
    finally:
        stream.request_cleanup()


def test_prefetch_reenters_datatable_tenant_scope_after_callback_context(
    tmp_path, monkeypatch
) -> None:
    """Lazy callback-thread acquisition must not depend on ambient context."""
    import io

    from backend.core.tables.storage import parquet
    from backend.modules.object_storage.local import LocalFilesystemBackend
    from backend.modules.object_storage.tenant_scoped import TenantScopedBackend

    tenant_id = uuid.uuid4()
    object_backend = TenantScopedBackend(LocalFilesystemBackend(tmp_path / "objects"))
    files = [_file(f"tables/{index}.parquet", 1, "") for index in range(3)]
    for index, data_file in enumerate(files):
        source = io.BytesIO()
        pq.write_table(pa.table({"id": [index]}), source)
        payload = source.getvalue()
        with tenant_scope(tenant_id):
            object_backend.put(data_file.parquet_object_key, payload)
    monkeypatch.setattr(parquet, "_get_backend", lambda: object_backend)
    monkeypatch.setattr(arrow_stream, "_resolve_active_files", lambda *_args: files)
    monkeypatch.setattr(arrow_stream, "_load_delete_positions", lambda _files: {})

    scratch = tmp_path / "scratch"
    scratch.mkdir()
    datatable = _native_datatable()
    stream_context = arrow_stream._open_datatable_arrow_stream(
        SimpleNamespace(), datatable, scratch_dir=scratch, governor=system_governor()
    )
    try:
        # The stream is opened under the tenant, but iteration models a
        # DuckDB callback that runs after that ambient scope is gone.
        with tenant_scope(tenant_id):
            stream = stream_context.__enter__()
        assert get_tenant_id() is None
        rows = [row for batch in stream.iter_batches(max_batch_rows=1) for row in batch.to_pylist()]
        assert rows == [{"id": index} for index in range(3)]
    finally:
        stream_context.__exit__(None, None, None)


def test_lazy_acquisition_preserves_delete_offsets_and_row_cap(tmp_path, monkeypatch) -> None:
    files = []
    for index in range(3):
        source = tmp_path / f"source-{index}.parquet"
        pq.write_table(pa.table({"id": [index * 10, index * 10 + 1]}), source)
        files.append(_file(f"object-{index}", 2, str(source)))
    delete_file = _file("delete", 0, "")
    delete_file.content = "delete"
    files.append(delete_file)

    def fetch(key: str, destination) -> int:
        source = next(file.source for file in files if file.parquet_object_key == key)
        shutil.copyfile(source, destination)
        return destination.stat().st_size

    datatable = _native_datatable()
    monkeypatch.setattr(arrow_stream, "_resolve_active_files", lambda *_args: files)
    monkeypatch.setattr(
        arrow_stream,
        "_load_delete_positions",
        lambda _files: {
            files[0].id: np.array([0], dtype=np.int64),
            files[1].id: np.array([1], dtype=np.int64),
        },
    )
    monkeypatch.setattr("backend.core.tables.storage.parquet.fetch_parquet_blob_to_path", fetch)

    with arrow_stream._open_datatable_arrow_stream(
        SimpleNamespace(), datatable, scratch_dir=tmp_path, governor=system_governor()
    ) as stream:
        rows = [
            row
            for batch in stream.iter_batches(row_offset=1, row_cap=2, max_batch_rows=1)
            for row in batch.to_pylist()
        ]
    assert rows == [{"id": 10}, {"id": 20}]


def test_resume_seek_skips_row_groups_with_delete_vectors(tmp_path, monkeypatch) -> None:
    source = tmp_path / "source.parquet"
    pq.write_table(pa.table({"id": list(range(12))}), source, row_group_size=4)
    data_file = _file("object", 12, str(source))
    delete_file = _file("delete", 0, "")
    delete_file.content = "delete"

    def fetch(_key: str, destination) -> int:
        shutil.copyfile(source, destination)
        return destination.stat().st_size

    datatable = _native_datatable()
    metrics: dict[str, float] = {}
    monkeypatch.setattr(
        arrow_stream, "_resolve_active_files", lambda *_args: [data_file, delete_file]
    )
    monkeypatch.setattr(
        arrow_stream,
        "_load_delete_positions",
        lambda _files: {data_file.id: np.array([2, 5], dtype=np.int64)},
    )
    monkeypatch.setattr("backend.core.tables.storage.parquet.fetch_parquet_blob_to_path", fetch)

    with arrow_stream._open_datatable_arrow_stream(
        SimpleNamespace(),
        datatable,
        scratch_dir=tmp_path,
        source_metrics=metrics,
        governor=system_governor(),
    ) as stream:
        rows = [
            row
            for batch in stream.iter_batches(row_offset=5, max_batch_rows=2)
            for row in batch.to_pylist()
        ]

    assert rows == [{"id": value} for value in range(7, 12)]
    assert metrics["decode_rows"] == 8


def test_text_metadata_does_not_erase_nested_or_native_footer_types() -> None:
    nested = pa.schema(
        [
            pa.field("object_value", pa.struct([pa.field("x", pa.int64())])),
            pa.field("list_value", pa.list_(pa.int64())),
            pa.field("map_value", pa.map_(pa.string(), pa.int64())),
            pa.field("binary_value", pa.binary()),
            pa.field("decimal_value", pa.decimal128(10, 2)),
            pa.field("time_value", pa.time64("us")),
            pa.field("timestamp_value", pa.timestamp("us")),
        ]
    )
    datatable = SimpleNamespace(columns=[{"name": field.name, "type": "TEXT"} for field in nested])

    declared = arrow_stream._schema_from_datatable(datatable)
    merged = arrow_stream._merge_declared_and_footer_schema(declared, nested)

    assert merged.equals(nested)


def test_schema_drift_matches_permissive_footer_unification() -> None:
    datatable = SimpleNamespace(columns=[{"name": "value", "type": "DOUBLE"}])
    declared = arrow_stream._schema_from_datatable(datatable)
    first = pa.schema([pa.field("value", pa.int32())])
    second = pa.schema([pa.field("value", pa.float32())])

    merged = arrow_stream._merge_declared_and_footer_schema(declared, first)
    merged = arrow_stream._merge_declared_and_footer_schema(merged, second)
    expected = pa.unify_schemas([declared, first, second], promote_options="permissive")
    assert merged.equals(expected)


def test_generator_close_does_not_wait_for_running_download(tmp_path) -> None:
    sources = []
    for index, rows in enumerate(([0, 1, 2], [3])):
        source = tmp_path / f"cancel-source-{index}.parquet"
        pq.write_table(pa.table({"id": rows}), source)
        sources.append(_file(f"cancel-object-{index}", len(rows), str(source)))
    started = threading.Event()
    release = threading.Event()
    cleaned = threading.Event()

    def fetch(key: str, destination) -> int:
        source = next(file.source for file in sources if file.parquet_object_key == key)
        if key.endswith("-1"):
            started.set()
            assert release.wait(5)
        shutil.copyfile(source, destination)
        return destination.stat().st_size

    scratch = tmp_path / "cancel-scratch"
    scratch.mkdir()
    stream = arrow_stream.DataTableArrowStream(
        governor=system_governor(),
        spilled=[],
        delete_positions={},
        schema=pa.schema([pa.field("id", pa.int64())]),
        column_names=["id"],
        live_row_count=4,
        data_files=sources,
        scratch_path=scratch,
        fetch_file=fetch,
        cleanup=lambda: (shutil.rmtree(scratch), cleaned.set()),
    )
    stream.prime()
    batches = stream.iter_batches(max_batch_rows=1)
    next(batches)
    next(batches)
    next(batches)  # schedules object-1 after yielding the third row
    assert started.wait(5)

    began = time.monotonic()
    batches.close()
    assert time.monotonic() - began < 0.5
    stream.request_cleanup()
    assert not cleaned.is_set()
    release.set()
    assert cleaned.wait(5)


def test_later_download_failure_keeps_prior_rows_and_error_taxonomy(tmp_path) -> None:
    source = tmp_path / "good.parquet"
    pq.write_table(pa.table({"id": [0, 1, 2]}), source)
    files = [_file("good", 3, str(source)), _file("bad", 1, "")]

    def fetch(key: str, destination) -> int:
        if key == "bad":
            raise OSError("object store unavailable")
        shutil.copyfile(source, destination)
        return destination.stat().st_size

    scratch = tmp_path / "failure-scratch"
    scratch.mkdir()
    stream = arrow_stream.DataTableArrowStream(
        governor=system_governor(),
        spilled=[],
        delete_positions={},
        schema=pa.schema([pa.field("id", pa.int64())]),
        column_names=["id"],
        live_row_count=4,
        data_files=files,
        scratch_path=scratch,
        fetch_file=fetch,
        cleanup=lambda: shutil.rmtree(scratch),
    )
    try:
        stream.prime()
        batches = stream.iter_batches(max_batch_rows=1)
        assert next(batches).to_pylist() == [{"id": 0}]
        assert next(batches).to_pylist() == [{"id": 1}]
        assert next(batches).to_pylist() == [{"id": 2}]
        with pytest.raises(BlobUnavailableError, match="unreadable"):
            next(batches)
    finally:
        stream.request_cleanup()


def test_iceberg_reader_streams_fresh_bounded_batches() -> None:
    batches = [pa.record_batch({"id": list(range(start, start + 3))}) for start in (0, 3, 6)]
    opened = 0

    def reader_factory(_columns=None):
        nonlocal opened
        opened += 1
        return iter(batches)

    stream = arrow_stream.DataTableArrowStream(
        governor=system_governor(),
        spilled=[],
        delete_positions={},
        schema=pa.schema([pa.field("id", pa.int64())]),
        column_names=["id"],
        live_row_count=9,
        batch_reader_factory=reader_factory,
    )

    def rows(offset: int = 0, cap: int | None = None) -> list[int]:
        return [
            value
            for batch in stream.iter_batches(row_offset=offset, row_cap=cap, max_batch_rows=2)
            for value in batch.column("id").to_pylist()
        ]

    assert rows(1, 4) == [1, 2, 3, 4]
    assert rows() == list(range(9))
    assert opened == 2


def test_open_iceberg_stream_uses_batch_reader_not_table(monkeypatch) -> None:
    from backend.core.tables.duckdb import storage
    from backend.models.tables.data_tables import STORAGE_FORMAT_ICEBERG

    batches = [pa.record_batch({"id": list(range(start, start + 2))}) for start in (0, 2)]
    calls: list[dict[str, object]] = []

    def reader_factory(**kwargs):
        assert kwargs.pop("governor").scope.kind == "viewer"
        calls.append(kwargs)
        return iter(batches)

    monkeypatch.setattr(
        storage,
        "_resolve_transaction",
        lambda *_args: SimpleNamespace(iceberg_snapshot_id=7, effective_row_count=4),
    )
    monkeypatch.setattr(
        "backend.core.tables.iceberg.reader.iceberg_arrow_batch_reader",
        reader_factory,
    )
    monkeypatch.setattr(
        "backend.core.tables.iceberg.reader.read_iceberg_arrow",
        lambda **_kwargs: (_ for _ in ()).throw(AssertionError("full table read")),
    )
    datatable = SimpleNamespace(
        id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        tenant_id=None,
        storage_format=STORAGE_FORMAT_ICEBERG,
        columns=[{"name": "id", "type": "BIGINT"}],
    )

    with arrow_stream._open_datatable_arrow_stream(
        SimpleNamespace(), datatable, governor=viewer_governor()
    ) as stream:
        rows = [row for batch in stream.iter_batches(max_batch_rows=1) for row in batch.to_pylist()]

    assert rows == [{"id": index} for index in range(4)]
    assert calls == [
        {
            "project_id": datatable.project_id,
            "datatable_id": datatable.id,
            "tenant_id": None,
            "snapshot_id": 7,
            "columns": None,
        }
    ]


def test_an_undeclared_column_null_in_the_first_file_reads_later_values() -> None:
    """Scoreboard Cards' player table failed every materialization with
    ``Unsupported cast from int64 to null``: a column the table never declared
    was all-null in its first file and integer in a later one."""

    from backend.core.tables.duckdb.merge import _conform_to_schema

    declared = arrow_stream._schema_from_datatable(_native_datatable())
    first = pa.table({"id": [0], "nextteamid": pa.array([None])})
    later = pa.table({"id": [1], "nextteamid": pa.array([42])})

    schema = arrow_stream._merge_declared_and_footer_schema(declared, first.schema)
    rows = [
        *_conform_to_schema(first, schema).to_pylist(),
        *_conform_to_schema(later, schema).to_pylist(),
    ]

    assert schema.field("nextteamid").type == pa.string()
    assert rows == [{"id": 0, "nextteamid": None}, {"id": 1, "nextteamid": "42"}]


def test_with_nothing_declared_the_first_footer_is_typed_too() -> None:
    schema = arrow_stream._merge_declared_and_footer_schema(
        pa.schema([]), pa.schema([pa.field("nextteamid", pa.null())])
    )

    assert schema.field("nextteamid").type == pa.string()


def test_a_matrix_of_empty_rows_is_the_empty_array() -> None:
    """A time-series source with no points rendered ``{{},{}}``, which Postgres
    refuses for a two-dimensional array, failing the whole materialization."""

    from backend.modules.ontology.timeseries.source_matrix_cache import _matrix_literal

    assert _matrix_literal(["{}", "{}"]) == "{}"
    assert _matrix_literal(["{1,2}", "{3,NULL}"]) == "{{1,2},{3,NULL}}"
