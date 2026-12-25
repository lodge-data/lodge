"""Native projection preserves snapshot/delete semantics with bounded byte reads."""

import uuid
from types import SimpleNamespace

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from backend.core.tables.duckdb.single import query_datatable
from backend.core.tables.storage.parquet_projection import read_projected_parquet
from backend.modules.object_storage import LocalFilesystemBackend


@pytest.mark.parametrize("encrypted", [False, True])
def test_projection_uses_ranges_and_preserves_schema(tmp_path, encrypted):
    table = pa.table({"id": [1, 2, 3], "value": [None, 2.5, 3.5], "payload": ["x" * 500000] * 3})
    pq.write_table(table, tmp_path / "data", compression="NONE", use_dictionary=False)
    lengths = []

    class RangeOnly(LocalFilesystemBackend):
        def get(self, key):
            raise AssertionError("projection must not download full object")

        def download_range_to(self, key, destination, *, offset, length):
            lengths.append(length)
            return super().download_range_to(key, destination, offset=offset, length=length)

    backend = RangeOnly(tmp_path)
    if encrypted:
        from cryptography.fernet import Fernet

        from backend.modules.object_storage import EncryptingBackend
        from backend.modules.object_storage.cipher import ChunkedAesGcmCipher

        data = (tmp_path / "data").read_bytes()
        backend = EncryptingBackend(
            backend, ChunkedAesGcmCipher(Fernet.generate_key(), chunk_bytes=16384)
        )
        backend.put("data", data)
    result = read_projected_parquet(backend, "data", ["ID", "value", "missing"])
    assert result.equals(table.select(["id", "value"]))
    assert sum(lengths) < (tmp_path / "data").stat().st_size // 5


def test_projection_coalesces_ranged_reads_across_row_groups(tmp_path):
    """Each ranged read is an HTTP request in production. A file with many
    row groups must not cost a request per page: pyarrow's pre-buffering
    plans the needed column chunks and fetches them in a few ranges."""

    rows = 20_000
    table = pa.table(
        {
            "ts": list(range(rows)),
            "value": [float(i) for i in range(rows)],
            "payload": ["x" * 200] * rows,
        }
    )
    pq.write_table(table, tmp_path / "data", row_group_size=500)  # 40 row groups
    calls = []

    class Counting(LocalFilesystemBackend):
        def get(self, key):
            raise AssertionError("projection must not download full object")

        def download_range_to(self, key, destination, *, offset, length):
            calls.append(length)
            return super().download_range_to(key, destination, offset=offset, length=length)

    result = read_projected_parquet(Counting(tmp_path), "data", ["ts", "value"])
    assert result.num_rows == rows
    assert result.column_names == ["ts", "value"]
    # Footer plus a handful of coalesced data ranges, not one per page (81
    # without pre-buffering for this file).
    assert len(calls) <= 6, calls


def test_legacy_range_fallback_and_io_failure(tmp_path):
    table = pa.table({"x": [1, 2], "unused": [3, 4]})
    pq.write_table(table, tmp_path / "data")

    class Legacy(LocalFilesystemBackend):
        def range_reader(self, key):
            raise NotImplementedError("legacy envelope")

    assert read_projected_parquet(Legacy(tmp_path), "data", ["x"]).equals(table.select(["x"]))

    class Broken(Legacy):
        def range_reader(self, key):
            raise OSError("provider failed")

        def get(self, key):
            raise AssertionError("IO error must not trigger fallback")

    with pytest.raises(OSError, match="provider failed"):
        read_projected_parquet(Broken(tmp_path), "data", ["x"])


def test_native_query_projection_matches_union_and_position_deletes(tmp_path, monkeypatch):
    import backend.core.tables.duckdb.storage as storage
    from backend.core.tables.access import resolve
    from backend.core.tables.storage import parquet

    tables = [
        pa.table({"id": [1, 1, 2], "value": [1, 100, 3], "unused": ["a"] * 3}),
        pa.table({"id": [1], "value": [2.5], "unused": ["b"]}),
        pa.table({"id": [1], "other": [9]}),
        pa.table({"old_only": [7]}),
    ]
    files = []
    for i, table in enumerate(tables):
        key = str(i)
        pq.write_table(table, tmp_path / key)
        files.append(SimpleNamespace(id=uuid.uuid4(), parquet_object_key=key, content="data"))
    files.append(SimpleNamespace(id=uuid.uuid4(), content="delete"))
    monkeypatch.setattr(storage, "_resolve_active_files", lambda *args: files)
    monkeypatch.setattr(storage, "_load_delete_positions", lambda *args: {files[0].id: [1]})
    monkeypatch.setattr(parquet, "_get_backend", lambda: LocalFilesystemBackend(tmp_path))
    storage._arrow_read_cache_clear()
    datatable = SimpleNamespace(
        id=uuid.uuid4(), project_id=uuid.uuid4(), tenant_id=None, storage_format="parquet"
    )
    sql = "SELECT id, value FROM dt WHERE id = ? ORDER BY value NULLS LAST"
    # There is no session to look a reader up in; read as a system worker does.
    monkeypatch.setattr(resolve, "worker_system_access_active", lambda: True)
    baseline = query_datatable(None, datatable, sql, params=[1], load_spatial=False)
    projected = query_datatable(
        None,
        datatable,
        sql,
        params=[1],
        load_spatial=False,
        source_columns=["id", "value"],
    )
    assert (
        projected.rows
        == baseline.rows
        == [{"id": 1, "value": 1.0}, {"id": 1, "value": 2.5}, {"id": 1, "value": None}]
    )
    assert projected.columns == baseline.columns
