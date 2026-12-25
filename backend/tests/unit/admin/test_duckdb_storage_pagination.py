import uuid
from types import SimpleNamespace
from unittest.mock import Mock

import pyarrow as pa
import pytest

from backend.core.tables.access import resolve
from backend.core.tables.duckdb import storage


def test_paginated_read_skips_files_before_requested_page(monkeypatch) -> None:
    files = [
        SimpleNamespace(
            id=uuid.uuid4(), content="data", row_count=3, parquet_object_key=f"file-{i}"
        )
        for i in range(3)
    ]
    loaded: list[str] = []

    monkeypatch.setattr(storage, "_resolve_active_files", lambda *_args: files)

    def load(key: str, columns=None) -> pa.Table:
        loaded.append(key)
        start = int(key.removeprefix("file-")) * 3
        return pa.table({"value": [start, start + 1, start + 2]})

    monkeypatch.setattr(storage, "_load_arrow_table", load)

    # A worker reads every row, so stored counts alone say which files to skip.
    monkeypatch.setattr(resolve, "worker_system_access_active", lambda: True)

    table = storage.read_datatable_arrow(
        Mock(),
        SimpleNamespace(
            id=uuid.uuid4(),
            storage_format="parquet",
            tenant_id=uuid.uuid4(),
            project_id=uuid.uuid4(),
        ),
        row_offset=5,
        row_cap=3,
    )

    assert table.to_pylist() == [{"value": 5}, {"value": 6}, {"value": 7}]
    assert loaded == ["file-1", "file-2"]


class TestArrowReadCache:
    @pytest.fixture(autouse=True)
    def _isolated_cache(self):
        storage._arrow_read_cache_clear()
        yield
        storage._arrow_read_cache_clear()

    def test_repeat_load_serves_from_cache(self, monkeypatch) -> None:
        monkeypatch.setattr(storage, "_ARROW_READ_CACHE_BYTES", 1024 * 1024)
        decoded: list[str] = []

        def read(key: str) -> pa.Table:
            decoded.append(key)
            return pa.table({"value": [1, 2, 3]})

        monkeypatch.setattr("backend.core.tables.storage.parquet.read_parquet_blob_as_arrow", read)
        first = storage._load_arrow_table("blob-a")
        second = storage._load_arrow_table("blob-a")
        assert decoded == ["blob-a"]
        assert first is second

    def test_projected_load_is_cached_per_column_set(self, monkeypatch) -> None:
        """The snapshot and the history passes of one time-series read ask for
        the same columns of the same immutable blob; the second must not go
        back to object storage. A different column set is a different entry."""

        monkeypatch.setattr(storage, "_ARROW_READ_CACHE_BYTES", 1024 * 1024)
        decoded: list[tuple[str, tuple[str, ...]]] = []

        def read(key: str, columns: list[str]) -> pa.Table:
            decoded.append((key, tuple(columns)))
            return pa.table({column: [1, 2] for column in columns})

        monkeypatch.setattr(
            "backend.core.tables.storage.parquet_projection.read_projected_parquet_blob", read
        )
        first = storage._load_arrow_table("blob-p", columns=["ts", "value"])
        second = storage._load_arrow_table("blob-p", columns=["value", "TS"])
        assert first is second  # same set, case and order aside
        assert decoded == [("blob-p", ("ts", "value"))]
        storage._load_arrow_table("blob-p", columns=["ts"])
        assert len(decoded) == 2

    def test_uncacheable_load_bypasses_cache(self, monkeypatch) -> None:
        monkeypatch.setattr(storage, "_ARROW_READ_CACHE_BYTES", 1024 * 1024)
        decoded: list[str] = []

        def read(key: str) -> pa.Table:
            decoded.append(key)
            return pa.table({"value": [1]})

        monkeypatch.setattr("backend.core.tables.storage.parquet.read_parquet_blob_as_arrow", read)
        storage._load_arrow_table("blob-d", cache=False)
        storage._load_arrow_table("blob-d", cache=False)
        assert decoded == ["blob-d", "blob-d"]
        assert not storage._arrow_read_cache

    def test_eviction_is_lru_by_bytes(self, monkeypatch) -> None:
        table = pa.table({"value": list(range(1000))})
        # Budget fits two tables, not three.
        monkeypatch.setattr(storage, "_ARROW_READ_CACHE_BYTES", int(table.nbytes) * 2 + 16)
        storage._arrow_read_cache_put("a", pa.table({"value": list(range(1000))}))
        storage._arrow_read_cache_put("b", pa.table({"value": list(range(1000))}))
        assert storage._arrow_read_cache_get("a") is not None  # refresh a
        storage._arrow_read_cache_put("c", pa.table({"value": list(range(1000))}))
        assert storage._arrow_read_cache_get("b") is None  # least recent evicted
        assert storage._arrow_read_cache_get("a") is not None
        assert storage._arrow_read_cache_get("c") is not None

    def test_overwrite_keeps_byte_counter_accurate(self, monkeypatch) -> None:
        table = pa.table({"value": list(range(1000))})
        monkeypatch.setattr(storage, "_ARROW_READ_CACHE_BYTES", int(table.nbytes) * 4)
        for _ in range(5):
            storage._arrow_read_cache_put("same", pa.table({"value": list(range(1000))}))
        assert storage._arrow_read_cache_bytes == int(table.nbytes)
        assert len(storage._arrow_read_cache) == 1

    def test_oversized_table_bypasses_cache(self, monkeypatch) -> None:
        table = pa.table({"value": list(range(1000))})
        monkeypatch.setattr(storage, "_ARROW_READ_CACHE_BYTES", int(table.nbytes))
        storage._arrow_read_cache_put("big", table)
        assert storage._arrow_read_cache_get("big") is None

    def test_zero_budget_disables_cache(self, monkeypatch) -> None:
        monkeypatch.setattr(storage, "_ARROW_READ_CACHE_BYTES", 0)
        decoded: list[str] = []

        def read(key: str) -> pa.Table:
            decoded.append(key)
            return pa.table({"value": [1]})

        monkeypatch.setattr("backend.core.tables.storage.parquet.read_parquet_blob_as_arrow", read)
        storage._load_arrow_table("blob-z")
        storage._load_arrow_table("blob-z")
        assert decoded == ["blob-z", "blob-z"]
        assert not storage._arrow_read_cache
