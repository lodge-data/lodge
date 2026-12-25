"""A native write never reserves another control connection under its capacity lock."""

from contextlib import contextmanager

import pytest

from backend.core.tables.iceberg.metered_fileio import WarehouseFile, WarehouseFileIO


@pytest.mark.parametrize("overwrite", [False, True])
def test_native_create_admits_before_capacity_lock(tmp_path, monkeypatch, overwrite):
    warehouse = tmp_path / "warehouse"
    namespace = warehouse / ("p_" + "a" * 32)
    namespace.mkdir(parents=True)
    path = namespace / "metadata.json"
    io = WarehouseFileIO({"warehouse": str(warehouse), "lodge.object-root": str(tmp_path)})
    active = False
    admitted = []

    @contextmanager
    def operation(self, name, **kwargs):
        assert not active, "nested control checkout while holding storage capacity"
        admitted.append(name)
        yield

    @contextmanager
    def capacity(**kwargs):
        nonlocal active
        active = True
        try:
            yield
        finally:
            active = False

    monkeypatch.setattr(WarehouseFile, "operation", operation)
    monkeypatch.setattr("backend.core.tables.iceberg.metered_fileio.storage_capacity", capacity)
    file = io.new_output(str(path))
    with file.create(overwrite=overwrite) as stream:
        assert active
        stream.write(b"complete metadata")
    assert path.read_bytes() == b"complete metadata"
    assert admitted == (["write"] if overwrite else ["write", "exists"])
    if not overwrite:
        with pytest.raises(FileExistsError):
            file.create()
        assert path.read_bytes() == b"complete metadata"
    assert not active
