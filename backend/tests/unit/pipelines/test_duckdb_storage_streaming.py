from __future__ import annotations

import uuid
from types import SimpleNamespace
from unittest.mock import MagicMock

import pyarrow as pa
import pytest

from backend.core.tables.duckdb import delete_positions, storage
from backend.tests.support.table_access import system_governor

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _no_cached_delete_positions():
    delete_positions._delete_position_cache_clear()
    yield
    delete_positions._delete_position_cache_clear()


def _file(name: str, content: str = "data") -> SimpleNamespace:
    return SimpleNamespace(id=name, parquet_object_key=f"objects/{name}", content=content)


def test_active_arrow_tables_downloads_on_iteration_in_file_order(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    files = [_file("first"), _file("second"), _file("third")]
    downloaded: list[str] = []
    session = MagicMock()
    datatable = SimpleNamespace()

    monkeypatch.setattr(storage, "_resolve_active_files", lambda *_: files)
    monkeypatch.setattr(storage, "_load_arrow_table", lambda key: downloaded.append(key) or key)
    monkeypatch.setattr(
        storage,
        "_filter_data_file",
        lambda data_file, table, _deletes: (data_file.id, table),
    )

    rows = storage._active_arrow_tables(session, datatable, None, governor=system_governor())
    assert downloaded == []
    assert next(rows) == ("first", "objects/first")
    assert downloaded == ["objects/first"]
    assert next(rows) == ("second", "objects/second")
    assert downloaded == ["objects/first", "objects/second"]
    assert next(rows) == ("third", "objects/third")
    assert downloaded == ["objects/first", "objects/second", "objects/third"]
    with pytest.raises(StopIteration):
        next(rows)


def test_active_arrow_tables_applies_delete_positions_without_eager_data_load(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    files = [_file("first"), _file("delete", "delete"), _file("second")]
    loaded: list[str] = []
    filtered: list[tuple[str, object]] = []

    monkeypatch.setattr(storage, "_resolve_active_files", lambda *_: files)
    monkeypatch.setattr(
        storage,
        "_load_delete_positions",
        lambda delete_files: {delete_files[0].id: {3}},
    )
    monkeypatch.setattr(
        storage,
        "_load_arrow_table",
        lambda key: loaded.append(key) or {"key": key},
    )

    def apply_filter(data_file, table, deletes):
        filtered.append((data_file.id, deletes))
        return table

    monkeypatch.setattr(storage, "_filter_data_file", apply_filter)

    rows = storage._active_arrow_tables(
        MagicMock(), SimpleNamespace(), None, governor=system_governor()
    )
    assert next(rows)["key"] == "objects/first"
    assert loaded == ["objects/first"]
    assert filtered == [("first", {"delete": {3}})]


def test_active_arrow_tables_propagates_download_failure_after_prior_output(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    files = [_file("first"), _file("second")]
    monkeypatch.setattr(storage, "_resolve_active_files", lambda *_: files)

    def load(key: str):
        if key.endswith("second"):
            raise storage.BlobUnavailableError("second unavailable")
        return key

    monkeypatch.setattr(storage, "_load_arrow_table", load)
    monkeypatch.setattr(storage, "_filter_data_file", lambda _file, table, _deletes: table)

    rows = storage._active_arrow_tables(
        MagicMock(), SimpleNamespace(), None, governor=system_governor()
    )
    assert next(rows) == "objects/first"
    with pytest.raises(storage.BlobUnavailableError, match="second unavailable"):
        next(rows)


def test_active_arrow_tables_close_stops_future_acquisition(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    files = [_file("first"), _file("second")]
    downloaded: list[str] = []
    monkeypatch.setattr(storage, "_resolve_active_files", lambda *_: files)
    monkeypatch.setattr(storage, "_load_arrow_table", lambda key: downloaded.append(key) or key)
    monkeypatch.setattr(storage, "_filter_data_file", lambda _file, table, _deletes: table)

    rows = storage._active_arrow_tables(
        MagicMock(), SimpleNamespace(), None, governor=system_governor()
    )
    assert next(rows) == "objects/first"
    rows.close()

    assert downloaded == ["objects/first"]


def test_delete_positions_use_unique_native_buffers_and_vectorized_filter(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    data_id = uuid.uuid4()
    delete_file = _file("delete", "delete")
    delete_table = pa.table(
        {
            "file_id": [str(data_id), str(data_id), "not-a-uuid", str(data_id)],
            "pos": [1, 3, 2, 1],
        }
    )
    monkeypatch.setattr(storage, "_load_arrow_table", lambda _key, **_kwargs: delete_table)

    positions = storage._load_delete_positions([delete_file])

    assert len(positions) == 1
    assert positions[data_id].dtype.name == "int64"
    assert positions[data_id].tolist() == [1, 3]
    from backend.core.tables.duckdb.merge import _filter_data_file

    data_file = SimpleNamespace(id=data_id)
    table = pa.table({"value": list(range(5))})
    filtered = _filter_data_file(data_file, table, positions)
    assert filtered.column("value").to_pylist() == [0, 2, 4]
