"""Manifest merging reads input metadata while its output stream remains open."""

import threading
from contextlib import contextmanager

import pyarrow as pa
import pytest
from pyiceberg.catalog.sql import SqlCatalog

from backend.core.tables.iceberg.metered_fileio import WarehouseFile, WarehouseFileIO
from backend.core.tables.iceberg.writer import ensure_table, iceberg_append
from backend.modules.object_storage.quota import StorageQuotaExceededError


@pytest.fixture
def guarded_io(tmp_path, monkeypatch):
    state = threading.local()
    sizes = []

    @contextmanager
    def operation(self, name, **kwargs):
        assert not getattr(state, "capacity", False), "nested admission under a capacity lock"
        yield

    @contextmanager
    def capacity(**kwargs):
        assert not getattr(state, "capacity", False)
        state.capacity = True
        sizes.append(kwargs.get("incoming_bytes"))
        try:
            yield
        finally:
            state.capacity = False

    monkeypatch.setattr(WarehouseFile, "operation", operation)
    monkeypatch.setattr("backend.core.tables.iceberg.metered_fileio.storage_capacity", capacity)
    warehouse = tmp_path / "warehouse"
    io = WarehouseFileIO({"warehouse": str(warehouse), "lodge.object-root": str(tmp_path)})
    path = warehouse / ("p_" + "a" * 32) / "manifest.avro"
    path.parent.mkdir(parents=True)
    return io, path, sizes


@pytest.mark.parametrize("overwrite", [False, True])
def test_avro_reads_while_open_and_commits_complete_bytes(guarded_io, overwrite):
    io, path, sizes = guarded_io
    original = path.with_name("original.avro")
    original.write_bytes(b"source manifest")
    if overwrite:
        path.write_bytes(b"old")
    output = io.new_output(str(path))
    payload = b"metadata" * (160 * 1024)  # Exercise disk-backed spooling too.
    with output.create(overwrite=overwrite) as stream:
        stream.write(payload)
        assert sizes == []
        with io.new_input(str(original)).open() as source:
            assert source.read() == b"source manifest"
    assert stream.closed
    assert path.read_bytes() == payload
    assert sizes == [len(payload)]
    stream.close()
    assert sizes == [len(payload)]
    if not overwrite:
        with pytest.raises(FileExistsError):
            output.create()


def test_aborted_manifest_does_not_write_or_reserve_capacity(guarded_io):
    io, path, sizes = guarded_io
    with pytest.raises(ValueError, match="cancel"):
        with io.new_output(str(path)).create() as stream:
            stream.write(b"incomplete")
            raise ValueError("cancel")
    assert stream.closed
    assert not path.exists()
    assert sizes == []


def test_manifest_capacity_denial_closes_buffer_without_writing(guarded_io, monkeypatch):
    io, path, _ = guarded_io

    @contextmanager
    def refuse(**kwargs):
        assert kwargs["incoming_bytes"] == len(b"complete")
        raise StorageQuotaExceededError("full")
        yield

    monkeypatch.setattr("backend.core.tables.iceberg.metered_fileio.storage_capacity", refuse)
    stream = io.new_output(str(path)).create()
    stream.write(b"complete")
    with pytest.raises(StorageQuotaExceededError):
        stream.close()
    assert stream.closed
    assert not path.exists()


def test_real_merge_keeps_manifest_reads_outside_write_capacity(guarded_io, tmp_path):
    _, _, sizes = guarded_io
    catalog = SqlCatalog(
        "buffer_test", uri="sqlite:///:memory:", warehouse=str(tmp_path / "warehouse"),
        **{
            "py-io-impl": "backend.core.tables.iceberg.metered_fileio.WarehouseFileIO",
            "lodge.object-root": str(tmp_path),
        },
    )
    schema = pa.schema([pa.field("id", pa.int64())])
    table = ensure_table(catalog, ("p_" + "a" * 32, "events"), schema)
    for value in range(21):
        iceberg_append(
            table, pa.table({"id": [value]}, schema=schema), idempotency_key=str(value)
        )
    assert table.scan().to_arrow().num_rows == 21
    assert len(table.current_snapshot().manifests(table.io)) < 10
    assert any(size is not None for size in sizes)
