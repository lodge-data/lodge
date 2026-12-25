"""Each immutable delete file is decoded once; a snapshot reads the union."""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pyarrow as pa
import pytest

from backend.core.middleware import tenant_context
from backend.core.tables.duckdb import delete_positions, storage

pytestmark = pytest.mark.unit

DATA_ID = uuid.uuid4()


@pytest.fixture(autouse=True)
def _fresh_cache(monkeypatch: pytest.MonkeyPatch):
    delete_positions._delete_position_cache_clear()
    reads: list[str] = []

    def load(key: str, **_kwargs: object) -> pa.Table:
        reads.append(key)
        return pa.table({"file_id": [str(DATA_ID)] * 2, "pos": [len(reads), 7]})

    monkeypatch.setattr(storage, "_load_arrow_table", load)
    yield reads
    delete_positions._delete_position_cache_clear()


def _delete(name: str) -> SimpleNamespace:
    return SimpleNamespace(id=name, parquet_object_key=f"deletes/{name}", content="delete")


def test_the_same_delete_files_are_read_once(_fresh_cache: list[str]) -> None:
    first = storage._load_delete_positions([_delete("a"), _delete("b")])
    again = storage._load_delete_positions([_delete("b"), _delete("a")])

    assert _fresh_cache == ["deletes/a", "deletes/b"]
    assert first[DATA_ID].tolist() == again[DATA_ID].tolist() == [1, 2, 7]


def test_a_new_delete_file_reads_only_itself(_fresh_cache: list[str]) -> None:
    storage._load_delete_positions([_delete("a")])
    grown = storage._load_delete_positions([_delete("a"), _delete("c")])

    assert _fresh_cache == ["deletes/a", "deletes/c"]
    assert grown[DATA_ID].tolist() == [1, 2, 7]


def test_tenants_never_share_an_entry(
    _fresh_cache: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tenant_context, "get_tenant_id", lambda: uuid.uuid4())
    storage._load_delete_positions([_delete("a")])
    storage._load_delete_positions([_delete("a")])

    assert _fresh_cache == ["deletes/a", "deletes/a"]


def test_cached_positions_cannot_be_modified(_fresh_cache: list[str]) -> None:
    single = storage._load_delete_positions([_delete("a")])
    merged = storage._load_delete_positions([_delete("a"), _delete("b")])

    for positions in (single, merged):
        with pytest.raises(ValueError):
            positions[DATA_ID][0] = 99


def test_budget_evicts_least_recent_and_zero_disables(
    _fresh_cache: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    # Each entry holds two int64 positions: 16 bytes.
    monkeypatch.setattr(delete_positions, "_DELETE_POSITION_CACHE_BYTES", 40)
    storage._load_delete_positions([_delete("a")])
    storage._load_delete_positions([_delete("b")])
    storage._load_delete_positions([_delete("a")])  # refresh a
    storage._load_delete_positions([_delete("c")])  # evicts b
    storage._load_delete_positions([_delete("a")])
    storage._load_delete_positions([_delete("b")])
    assert _fresh_cache == ["deletes/a", "deletes/b", "deletes/c", "deletes/b"]

    monkeypatch.setattr(delete_positions, "_DELETE_POSITION_CACHE_BYTES", 0)
    storage._load_delete_positions([_delete("a")])
    storage._load_delete_positions([_delete("a")])
    assert _fresh_cache[-2:] == ["deletes/a", "deletes/a"]
