"""Process-wide cache of decoded upsert key columns per immutable data file.

``_compute_delete_positions`` must compare every incoming key against every
active data file. Data files are copy-on-write and never rewritten — a
``DataTableFile`` row's parquet content is immutable for the life of its id —
so the decoded key columns of a file can be cached across commits. Without
this cache a streaming connector sync re-downloaded every active file's key
columns from blob storage on every materialization batch, which is quadratic
in table size and was the dominant cost of large syncs: every
batch paid blob I/O for every active file.

The active-file *list* is read fresh from the database on every commit; only
the per-file key decode is cached, so concurrent writers and compaction stay
correct — files that get ended simply stop being asked for and age out.
"""

from __future__ import annotations

import threading
import uuid
from collections import OrderedDict
from collections.abc import Callable, Iterable
from typing import Any

# Fallback budget for total cached key rows across all files (LRU beyond
# it), shared by every worker thread in the process; deployments size the
# real budget with LODGE_UPSERT_KEY_CACHE_MAX_ROWS. Honest budget math: with
# unique keys stored as bare ints, each row costs roughly a dict slot
# (~100B) plus a short string key (~55B) plus a position int (~28B), call it
# ~200B — so 1.5M rows is ~300MB, more for composite tuple keys. A budget
# smaller than the combined key count of concurrently syncing tables churns
# evictions and degrades upserts back to per-commit blob re-reads.
MAX_CACHED_KEY_ROWS = 1_500_000


def _configured_max_rows() -> int:
    # Import-time read with a cycle-avoiding local import; the value is
    # static per process. Only a missing settings module (bare tooling)
    # falls back — a malformed value should fail loudly, not silently
    # shrink the budget into the documented thrash regime.
    try:
        from backend.config import settings
    except ImportError:  # pragma: no cover - settings unavailable in tooling
        return MAX_CACHED_KEY_ROWS
    return int(settings.upsert_key_cache_max_rows)


class FileKeyIndex:
    """Key values of one immutable data file, mapped to their row positions.

    Upsert keys are overwhelmingly unique (they are primary keys), so a
    position is stored as a bare int and only promoted to a list on
    duplicates — a one-element list per row would roughly double memory.
    """

    __slots__ = ("positions_by_key", "row_count")

    def __init__(self, positions_by_key: dict[Any, int | list[int]], row_count: int) -> None:
        self.positions_by_key = positions_by_key
        self.row_count = row_count

    def positions_for(self, incoming_keys: Iterable[Any]) -> list[int]:
        positions: list[int] = []
        for key in incoming_keys:
            matched = self.positions_by_key.get(key)
            if matched is None:
                continue
            if isinstance(matched, int):
                positions.append(matched)
            else:
                positions.extend(matched)
        # Callers historically received positions in ascending row order.
        positions.sort()
        return positions


def build_file_key_index(
    columns: list[list[Any]],
    *,
    cancellation_check: Callable[[], None] | None = None,
) -> FileKeyIndex:
    """Index one file's decoded key column(s) by key value.

    ``columns`` is one list per key column, all the same length. Single-column
    keys index the bare value; composite keys index the tuple, matching the
    shapes ``_incoming_key_set`` produces.
    """

    row_count = len(columns[0]) if columns else 0
    positions_by_key: dict[Any, int | list[int]] = {}
    values: Iterable[Any] = columns[0] if len(columns) == 1 else zip(*columns)
    for pos, key in enumerate(values):
        if cancellation_check is not None and pos % 10_000 == 0:
            cancellation_check()
        existing = positions_by_key.get(key)
        if existing is None:
            positions_by_key[key] = pos
        elif isinstance(existing, int):
            positions_by_key[key] = [existing, pos]
        else:
            existing.append(pos)
    return FileKeyIndex(positions_by_key, row_count)


class FileKeyIndexCache:
    """Thread-safe LRU over per-file key indexes, bounded by total key rows."""

    def __init__(self, max_rows: int = MAX_CACHED_KEY_ROWS) -> None:
        self._max_rows = max_rows
        self._lock = threading.Lock()
        self._entries: OrderedDict[tuple[uuid.UUID, tuple[str, ...]], FileKeyIndex] = OrderedDict()
        self._total_rows = 0

    def get(self, file_id: uuid.UUID, key_columns: tuple[str, ...]) -> FileKeyIndex | None:
        entry_key = (file_id, key_columns)
        with self._lock:
            index = self._entries.get(entry_key)
            if index is not None:
                self._entries.move_to_end(entry_key)
            return index

    def put(
        self,
        file_id: uuid.UUID,
        key_columns: tuple[str, ...],
        index: FileKeyIndex,
    ) -> None:
        if index.row_count > self._max_rows:
            # A single oversized file would evict everything else for no
            # lasting benefit; serve it uncached.
            return
        with self._lock:
            previous = self._entries.pop((file_id, key_columns), None)
            if previous is not None:
                self._total_rows -= previous.row_count
            self._entries[(file_id, key_columns)] = index
            self._total_rows += index.row_count
            while self._total_rows > self._max_rows and self._entries:
                _, evicted = self._entries.popitem(last=False)
                self._total_rows -= evicted.row_count

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()
            self._total_rows = 0


file_key_index_cache = FileKeyIndexCache(max_rows=_configured_max_rows())

__all__ = [
    "MAX_CACHED_KEY_ROWS",
    "FileKeyIndex",
    "FileKeyIndexCache",
    "build_file_key_index",
    "file_key_index_cache",
]
