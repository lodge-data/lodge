"""Opt-in wall/heap evidence for pipelined Arrow acquisition."""

from __future__ import annotations

import os
import shutil
import tempfile
import time
import tracemalloc
import uuid
from pathlib import Path
from types import SimpleNamespace

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from backend.core.tables.duckdb import arrow_stream, delete_positions, storage
from backend.core.tables.duckdb.merge import _filter_data_file
from backend.core.tables.storage import tiered_read
from backend.models.tables.data_tables import STORAGE_FORMAT_NATIVE
from backend.tests.support.table_access import system_governor

pytestmark = pytest.mark.skipif(
    os.environ.get("LODGE_RUN_ARROW_STREAM_BENCHMARK") != "1",
    reason="set LODGE_RUN_ARROW_STREAM_BENCHMARK=1",
)


def test_pipelined_acquisition_wall_and_heap_bound(tmp_path, monkeypatch) -> None:
    files = []
    for index in range(32):
        source = tmp_path / f"source-{index}.parquet"
        pq.write_table(pa.table({"id": list(range(index * 100, index * 100 + 100))}), source)
        files.append(
            SimpleNamespace(
                id=uuid.uuid4(),
                content="data",
                row_count=100,
                parquet_object_key=f"object-{index}",
                source=str(source),
            )
        )

    def fetch(key: str, destination) -> int:
        source = next(file.source for file in files if file.parquet_object_key == key)
        time.sleep(0.005)
        shutil.copyfile(source, destination)
        return destination.stat().st_size

    def sequential_wall() -> float:
        started = time.perf_counter()
        with tempfile.TemporaryDirectory(dir=tmp_path) as scratch:
            for index, file in enumerate(files):
                destination = Path(scratch) / f"sequential-{index}.parquet"
                fetch(file.parquet_object_key, destination)
                for batch in pq.ParquetFile(destination).iter_batches(batch_size=25):
                    time.sleep(0.004)  # representative consumer decode/work
                    assert batch.num_rows
        return time.perf_counter() - started

    datatable = SimpleNamespace(
        id=uuid.uuid4(),
        tenant_id=None,
        storage_format=STORAGE_FORMAT_NATIVE,
        columns=[{"name": "id", "type": "BIGINT"}],
    )
    monkeypatch.setattr(arrow_stream, "_resolve_active_files", lambda *_args: files)
    monkeypatch.setattr(arrow_stream, "_load_delete_positions", lambda _files: {})
    monkeypatch.setattr("backend.core.tables.storage.parquet.fetch_parquet_blob_to_path", fetch)

    sequential = sequential_wall()
    tracemalloc.start()
    started = time.perf_counter()
    with arrow_stream._open_datatable_arrow_stream(
        SimpleNamespace(), datatable, scratch_dir=tmp_path
    ) as stream:
        rows = 0
        for batch in stream.iter_batches(max_batch_rows=25):
            time.sleep(0.004)
            rows += batch.num_rows
    elapsed = time.perf_counter() - started
    _current, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    assert rows == 3_200
    assert elapsed < sequential * 0.95
    print(
        {
            "files": len(files),
            "rows": rows,
            "sequential_wall_seconds": sequential,
            "pipelined_wall_seconds": elapsed,
            "peak_heap_bytes": peak,
        }
    )


def test_delete_index_native_memory_and_filter_benchmark(monkeypatch) -> None:
    data_id = uuid.uuid4()
    rows = 100_000
    delete_table = pa.table(
        {
            "file_id": [str(data_id)] * rows,
            "pos": list(range(0, rows, 2)) * 2,
        }
    )
    monkeypatch.setattr(storage, "_load_arrow_table", lambda _key, **_kwargs: delete_table)
    delete_file = SimpleNamespace(parquet_object_key="delete-object")
    # Measure the decode, not a cache hit from an earlier run in this process.
    delete_positions._delete_position_cache_clear()
    data_file = SimpleNamespace(id=data_id)
    table = pa.table({"value": list(range(rows))})

    tracemalloc.start()
    started = time.perf_counter()
    positions = storage._load_delete_positions([delete_file])
    filtered = _filter_data_file(data_file, table, positions)
    elapsed = time.perf_counter() - started
    _current, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    assert positions[data_id].nbytes == (rows // 2) * 8
    assert filtered.num_rows == rows // 2
    print(
        {
            "delete_rows": rows,
            "kept_rows": filtered.num_rows,
            "wall_seconds": elapsed,
            "peak_heap_bytes": peak,
            "native_index_bytes": positions[data_id].nbytes,
        }
    )


def test_iceberg_batch_stream_wall_and_heap_bound() -> None:
    def reader():
        for start in range(0, 3_200, 100):
            yield pa.record_batch({"id": list(range(start, start + 100))})

    stream = arrow_stream.DataTableArrowStream(
        governor=system_governor(),
        spilled=[],
        delete_positions={},
        schema=pa.schema([pa.field("id", pa.int64())]),
        column_names=["id"],
        live_row_count=3_200,
        batch_reader_factory=reader,
    )
    tracemalloc.start()
    started = time.perf_counter()
    rows = 0
    for batch in stream.iter_batches(max_batch_rows=25):
        time.sleep(0.001)  # representative downstream decode/work
        rows += batch.num_rows
    elapsed = time.perf_counter() - started
    _current, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    assert rows == 3_200
    print(
        {
            "format": "iceberg",
            "rows": rows,
            "wall_seconds": elapsed,
            "peak_heap_bytes": peak,
            "input_batches": 32,
        }
    )


def test_archive_batch_stream_wall_and_heap_bound(tmp_path, monkeypatch) -> None:
    source = tmp_path / "archive.parquet"
    pq.write_table(pa.table({"id": list(range(3_200))}), source)

    def fetch(_key: str, destination: Path) -> int:
        shutil.copyfile(source, destination)
        return destination.stat().st_size

    monkeypatch.setattr("backend.core.tables.storage.parquet.fetch_parquet_blob_to_path", fetch)
    datatable = SimpleNamespace(
        id=uuid.uuid4(), tenant_id=None, archived_parquet_key="archive/object.parquet"
    )
    metrics: dict[str, float] = {}
    tracemalloc.start()
    started = time.perf_counter()
    rows = 0
    with tiered_read._open_archive_row_stream(
        datatable,
        limit=None,
        offset=0,
        include_internal_columns=False,
        row_filter=None,
        batch_rows=100,
        source_metrics=metrics,
    ) as stream:
        for batch in stream.iter_batches():
            time.sleep(0.001)
            rows += len(batch)
    elapsed = time.perf_counter() - started
    _current, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    assert rows == 3_200
    assert metrics["file_count"] == 1
    assert metrics["decode_rows"] == 3_200
    assert metrics["scratch_active_bytes"] == 0
    print(
        {
            "format": "archive",
            "rows": rows,
            "wall_seconds": elapsed,
            "peak_heap_bytes": peak,
            "compressed_bytes": metrics["compressed_bytes_fetched"],
        }
    )
