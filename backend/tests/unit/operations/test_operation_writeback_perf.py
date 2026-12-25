"""Unit tests for fast interactive operation execution & write-back planning helpers."""

from __future__ import annotations

import json
import sys
import uuid
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from backend.core.middleware.principal_context import worker_system_access_active
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.tables.ingestion.column_schema import (
    INTERNAL_ROW_ID_COLUMN,
    INTERNAL_ROW_SOURCES_COLUMN,
)
from backend.core.tables.storage import parquet as parquet_storage
from backend.core.tables.storage.parquet_cache import (
    _ImmutableParquetCache,
    clear_parquet_cache,
    is_immutable_transaction_parquet_key,
)
from backend.modules.ontology.source_writeback import row_lineage


def test_worker_system_access_active_does_not_import_workers(monkeypatch):
    monkeypatch.delitem(sys.modules, "backend.workers.access_context", raising=False)
    assert worker_system_access_active() is False
    assert "backend.workers.access_context" not in sys.modules


def test_parquet_cache_isolates_tenants_and_backends_and_evicts():
    cache = _ImmutableParquetCache(max_entry_bytes=16, max_total_bytes=20)

    class _Backend:
        pass

    backend_a = _Backend()
    backend_b = _Backend()
    tenant_a = uuid.uuid4()
    tenant_b = uuid.uuid4()
    key = f"datatables/{uuid.uuid4()}/{uuid.uuid4()}/transactions/{uuid.uuid4()}.parquet"

    # Unscoped callers (tenant_id=None) never populate or read the cache.
    cache.put(backend_a, None, key, b"unscoped")
    assert cache.get(backend_a, None, key) is None

    cache.put(backend_a, tenant_a, key, b"0123456789")
    assert cache.get(backend_a, tenant_a, key) == b"0123456789"
    assert cache.get(backend_a, tenant_b, key) is None
    assert cache.get(backend_b, tenant_a, key) is None

    # Evicts oldest entry when total bytes exceed budget
    key2 = f"datatables/{uuid.uuid4()}/{uuid.uuid4()}/transactions/{uuid.uuid4()}.parquet"
    cache.put(backend_a, tenant_a, key2, b"abcdefghijkl")
    assert cache.get(backend_a, tenant_a, key) is None
    assert cache.get(backend_a, tenant_a, key2) == b"abcdefghijkl"

    # Rejects oversized entries
    key3 = f"datatables/{uuid.uuid4()}/{uuid.uuid4()}/transactions/{uuid.uuid4()}.parquet"
    cache.put(backend_a, tenant_a, key3, b"x" * 17)
    assert cache.get(backend_a, tenant_a, key3) is None


def test_fetch_parquet_blob_to_path_caches_only_immutable_transaction_keys(
    tmp_path: Path, monkeypatch
):
    clear_parquet_cache()
    calls: list[str] = []

    class FakeBackend:
        def download_to(self, key: str, handle: Any) -> int:
            calls.append(key)
            data = f"bytes:{key}".encode()
            handle.write(data)
            return len(data)

    backend = FakeBackend()
    monkeypatch.setattr(parquet_storage, "_get_backend", lambda: backend)

    tenant_a = uuid.uuid4()
    tenant_b = uuid.uuid4()
    tx_key = f"datatables/{uuid.uuid4()}/{uuid.uuid4()}/transactions/{uuid.uuid4()}.parquet"
    archive_key = f"datatables/{uuid.uuid4()}/{uuid.uuid4()}/archive.parquet"
    assert is_immutable_transaction_parquet_key(tx_key) is True
    assert is_immutable_transaction_parquet_key(archive_key) is False

    with tenant_scope(tenant_a):
        p1 = tmp_path / "a1.parquet"
        p2 = tmp_path / "a2.parquet"
        n1 = parquet_storage.fetch_parquet_blob_to_path(tx_key, p1)
        n2 = parquet_storage.fetch_parquet_blob_to_path(tx_key, p2)
        assert n1 == n2 == len(f"bytes:{tx_key}".encode())
        assert p1.read_bytes() == p2.read_bytes()
        assert calls == [tx_key]

        # Non-transaction keys bypass cache every time
        parquet_storage.fetch_parquet_blob_to_path(archive_key, tmp_path / "arch1.parquet")
        parquet_storage.fetch_parquet_blob_to_path(archive_key, tmp_path / "arch2.parquet")
        assert calls == [tx_key, archive_key, archive_key]

    # Different tenant never receives tenant_a's cached bytes
    with tenant_scope(tenant_b):
        parquet_storage.fetch_parquet_blob_to_path(tx_key, tmp_path / "b1.parquet")
        assert calls == [tx_key, archive_key, archive_key, tx_key]

    clear_parquet_cache()


def test_walk_batches_multiple_lineage_rows_for_same_snapshot(monkeypatch):
    project_id = uuid.uuid4()
    synced_id = uuid.uuid4()
    snapshot_id = uuid.uuid4()
    synced_table = SimpleNamespace(
        id=synced_id,
        project_id=project_id,
        connector_config_id=uuid.uuid4(),
        display_name="Pipeline Sheet",
    )
    open_calls: list[tuple[uuid.UUID, uuid.UUID | None]] = []

    @contextmanager
    def fake_open_row_stream(_session, table, *, transaction_id=None, row_filter=None, **_kw):
        open_calls.append((table.id, transaction_id))
        rows = [
            {INTERNAL_ROW_ID_COLUMN: "r1", "Status": "Identified"},
            {INTERNAL_ROW_ID_COLUMN: "r2", "Status": "Prospect"},
            {INTERNAL_ROW_ID_COLUMN: "r3", "Status": "Ignored"},
        ]
        if row_filter:
            rows = [
                row
                for row in rows
                if all(pred(row.get(col_name)) for col_name, pred in row_filter.items())
            ]
        yield SimpleNamespace(iter_batches=lambda: iter([rows]))

    monkeypatch.setattr(
        row_lineage,
        "visible_scoped_row_or_none",
        lambda _s, _m, tid: synced_table if tid == synced_id else None,
    )

    walk = row_lineage._Walk(
        session=None, project_id=project_id, open_stream=fake_open_row_stream
    )  # type: ignore[arg-type]
    start = {
        INTERNAL_ROW_SOURCES_COLUMN: json.dumps(
            {
                "rows": [
                    [str(synced_id), str(snapshot_id), "r1"],
                    [str(synced_id), str(snapshot_id), "r2"],
                ]
            }
        )
    }
    found, reason = walk.terminal_rows(start, {synced_id})
    assert reason is None
    assert [row[INTERNAL_ROW_ID_COLUMN] for _, _, row in found] == ["r1", "r2"]
    assert open_calls == [(synced_id, snapshot_id)]
