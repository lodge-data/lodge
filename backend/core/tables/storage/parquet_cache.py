"""Bounded, tenant-scoped in-process LRU cache for immutable transaction Parquet blobs.

Transaction Parquet files (``datatables/<project>/<table/transactions/<tx>.parquet``)
are content-immutable once committed under their unique transaction UUID. Small
snapshots read repeatedly on interactive paths (for example source write-back
lineage walks across a pipeline) previously paid a full object-storage download,
decryption, and metering round trip on every edit.

The cache is keyed by ``(id(backend), tenant_id, key)`` so tenants and distinct
storage backends never share cached bytes, bounded in both single-entry size and
total resident bytes, and explicitly invalidated on local writes to ``key``.
"""

from __future__ import annotations

import threading
import uuid
import weakref
from collections import OrderedDict
from typing import Any

_MAX_ENTRY_BYTES = 4 * 1024 * 1024
_MAX_TOTAL_BYTES = 64 * 1024 * 1024

_CacheKey = tuple[int, uuid.UUID, str]


class _ImmutableParquetCache:
    def __init__(
        self,
        *,
        max_entry_bytes: int = _MAX_ENTRY_BYTES,
        max_total_bytes: int = _MAX_TOTAL_BYTES,
    ) -> None:
        self._max_entry_bytes = max_entry_bytes
        self._max_total_bytes = max_total_bytes
        self._lock = threading.Lock()
        self._entries: OrderedDict[_CacheKey, bytes] = OrderedDict()
        self._backend_finalizers: dict[int, weakref.finalize] = {}
        self._total_bytes = 0

    def _evict_backend(self, backend_id: int) -> None:
        with self._lock:
            self._backend_finalizers.pop(backend_id, None)
            matching = [k for k in self._entries if k[0] == backend_id]
            for cache_key in matching:
                removed = self._entries.pop(cache_key, None)
                if removed is not None:
                    self._total_bytes -= len(removed)

    def get(self, backend: Any, tenant_id: uuid.UUID | None, key: str) -> bytes | None:
        if tenant_id is None:
            return None
        cache_key: _CacheKey = (id(backend), tenant_id, key)
        with self._lock:
            payload = self._entries.get(cache_key)
            if payload is not None:
                self._entries.move_to_end(cache_key)
            return payload

    def put(self, backend: Any, tenant_id: uuid.UUID | None, key: str, payload: bytes) -> None:
        if tenant_id is None:
            return
        size = len(payload)
        if size <= 0 or size > self._max_entry_bytes:
            return
        backend_id = id(backend)
        cache_key: _CacheKey = (backend_id, tenant_id, key)
        with self._lock:
            if backend_id not in self._backend_finalizers:
                try:
                    self._backend_finalizers[backend_id] = weakref.finalize(
                        backend, self._evict_backend, backend_id
                    )
                except TypeError:
                    # Non-weakrefable backend instances cannot be tracked safely against id() reuse.
                    return
            previous = self._entries.pop(cache_key, None)
            if previous is not None:
                self._total_bytes -= len(previous)
            while self._entries and self._total_bytes + size > self._max_total_bytes:
                _, evicted = self._entries.popitem(last=False)
                self._total_bytes -= len(evicted)
            self._entries[cache_key] = payload
            self._total_bytes += size

    def invalidate_key(self, key: str) -> None:
        with self._lock:
            matching = [cache_key for cache_key in self._entries if cache_key[2] == key]
            for cache_key in matching:
                removed = self._entries.pop(cache_key, None)
                if removed is not None:
                    self._total_bytes -= len(removed)

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()
            for finalizer in self._backend_finalizers.values():
                finalizer.detach()
            self._backend_finalizers.clear()
            self._total_bytes = 0


_CACHE = _ImmutableParquetCache()


def is_immutable_transaction_parquet_key(key: str) -> bool:
    """True for UUID-keyed DataTable transaction snapshots written once."""
    return "/transactions/" in key and key.endswith(".parquet")


def get_cached_parquet_bytes(
    backend: Any, tenant_id: uuid.UUID | None, key: str
) -> bytes | None:
    if not is_immutable_transaction_parquet_key(key):
        return None
    return _CACHE.get(backend, tenant_id, key)


def put_cached_parquet_bytes(
    backend: Any, tenant_id: uuid.UUID | None, key: str, payload: bytes
) -> None:
    if not is_immutable_transaction_parquet_key(key):
        return
    _CACHE.put(backend, tenant_id, key, payload)


def invalidate_cached_parquet_key(key: str) -> None:
    _CACHE.invalidate_key(key)


def clear_parquet_cache() -> None:
    _CACHE.clear()


__all__ = [
    "_MAX_ENTRY_BYTES",
    "_MAX_TOTAL_BYTES",
    "clear_parquet_cache",
    "get_cached_parquet_bytes",
    "invalidate_cached_parquet_key",
    "is_immutable_transaction_parquet_key",
    "put_cached_parquet_bytes",
]
