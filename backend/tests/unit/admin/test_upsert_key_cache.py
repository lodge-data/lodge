"""Per-file upsert key index cache behavior."""

from __future__ import annotations

import uuid

from backend.core.tables.transactions.upsert_key_cache import (
    FileKeyIndexCache,
    build_file_key_index,
)


def test_single_column_index_matches_and_sorts_positions() -> None:
    index = build_file_key_index([["a", "b", "a", "c"]])

    assert index.row_count == 4
    assert index.positions_for({"c", "a"}) == [0, 2, 3]
    assert index.positions_for({"missing"}) == []


def test_composite_key_index_matches_tuples() -> None:
    index = build_file_key_index([["a", "a", "b"], [1, 2, 1]])

    assert index.positions_for({("a", 2), ("b", 1)}) == [1, 2]
    assert index.positions_for({("a", 3)}) == []


def test_cache_evicts_least_recently_used_by_total_rows() -> None:
    cache = FileKeyIndexCache(max_rows=5)
    old = uuid.uuid4()
    warm = uuid.uuid4()
    new = uuid.uuid4()
    key = ("id",)

    cache.put(old, key, build_file_key_index([["a", "b"]]))
    cache.put(warm, key, build_file_key_index([["d", "e"]]))
    assert cache.get(old, key) is not None  # refresh recency
    cache.put(new, key, build_file_key_index([["f", "g", "h"]]))

    assert cache.get(warm, key) is None
    assert cache.get(old, key) is not None
    assert cache.get(new, key) is not None


def test_cache_serves_oversized_index_uncached() -> None:
    cache = FileKeyIndexCache(max_rows=2)
    small = uuid.uuid4()
    big = uuid.uuid4()
    key = ("id",)

    cache.put(small, key, build_file_key_index([["a"]]))
    cache.put(big, key, build_file_key_index([["b", "c", "d"]]))

    assert cache.get(big, key) is None
    assert cache.get(small, key) is not None


def test_cache_replaces_existing_entry_without_double_counting() -> None:
    cache = FileKeyIndexCache(max_rows=4)
    file_id = uuid.uuid4()
    key = ("id",)

    cache.put(file_id, key, build_file_key_index([["a", "b"]]))
    cache.put(file_id, key, build_file_key_index([["a", "b", "c"]]))
    cache.put(uuid.uuid4(), key, build_file_key_index([["d"]]))

    replaced = cache.get(file_id, key)
    assert replaced is not None and replaced.row_count == 3
