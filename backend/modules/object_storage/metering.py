"""Storage operation accounting around the public backend interface."""

import threading
from collections import OrderedDict
from contextlib import nullcontext
from typing import IO, Iterator

from backend.core.middleware.tenant_context import get_tenant_id
from backend.modules.metering.operation import resource_operation
from backend.modules.object_storage.quota import HEALTH_PROBE_TENANT_ID, StorageQuotaBackend
from backend.modules.object_storage.range_reader import PlainRangeReader

#: Stored sizes remembered per process. Every object this layer serves is an
#: immutable blob written once under a unique key, and a ranged read starts by
#: asking its size: one provider HEAD plus an admission and a settlement, paid
#: again for every reader of the same key. A cold time-series read of five
#: price files spent more time on those size lookups than on the bytes. The
#: cache is bounded and dropped for a key this process overwrites or deletes;
#: a size that went stale through another writer fails a read loudly at the
#: range check rather than returning the wrong bytes.
_STORED_SIZE_CACHE_ENTRIES = 4096


class MeteredStorageBackend(StorageQuotaBackend):
    def __init__(self, inner, *, signing_secret: str = "", tenant_scoped: bool = False):
        super().__init__(inner, max_bytes=0)
        self.signing_secret = signing_secret
        self.tenant_scoped = tenant_scoped
        self._stored_sizes: OrderedDict[str, int] = OrderedDict()
        self._stored_sizes_lock = threading.Lock()

    def _forget_stored_size(self, key: str) -> None:
        with self._stored_sizes_lock:
            self._stored_sizes.pop(key, None)

    @property
    def inner(self):
        return self._inner

    def _operation(self, name: str):
        tenant_id = get_tenant_id()
        if tenant_id == HEALTH_PROBE_TENANT_ID:
            return nullcontext()
        return resource_operation(
            metric="storage_operations",
            tenant_id=tenant_id,
            operation=f"storage.{name}",
            enforce=name != "delete",
        )

    def put(self, key, data, *, content_type=None):
        self._forget_stored_size(key)
        with self._operation("put"):
            return self._inner.put(key, data, content_type=content_type)

    def get(self, key: str) -> bytes:
        with self._operation("get"):
            return self._inner.get(key)

    def download_to(self, key: str, destination: IO[bytes]) -> int:
        with self._operation("download"):
            return self._inner.download_to(key, destination)

    def range_reader(self, key: str) -> PlainRangeReader:
        # Keep size and every provider range inside admission/accounting.
        return PlainRangeReader(self, key)

    def download_range_to(
        self, key: str, destination: IO[bytes], *, offset: int, length: int
    ) -> int:
        with self._operation("download_range"):
            return self._inner.download_range_to(key, destination, offset=offset, length=length)

    def stored_size(self, key: str) -> int:
        with self._stored_sizes_lock:
            cached = self._stored_sizes.get(key)
            if cached is not None:
                self._stored_sizes.move_to_end(key)
                return cached
        with self._operation("size"):
            size = self._inner.stored_size(key)
        with self._stored_sizes_lock:
            self._stored_sizes[key] = size
            self._stored_sizes.move_to_end(key)
            while len(self._stored_sizes) > _STORED_SIZE_CACHE_ENTRIES:
                self._stored_sizes.popitem(last=False)
        return size

    def exists(self, key: str) -> bool:
        with self._operation("exists"):
            return self._inner.exists(key)

    def delete(self, key: str) -> None:
        self._forget_stored_size(key)
        with self._operation("delete"):
            self._inner.delete(key)

    def list(self, prefix: str = "") -> Iterator[str]:
        with self._operation("list"):
            yield from self._inner.list(prefix)

    def generate_download_url(self, key: str, *, expires_in_seconds: int = 300) -> str:
        from backend.modules.object_storage.base import ObjectStorageError
        from backend.modules.object_storage.download_tokens import make_resource_download_token

        tenant_id = get_tenant_id()
        if self.tenant_scoped:
            prefix = f"tenants/{tenant_id}/"
            if tenant_id is None or not key.startswith(prefix):
                raise ObjectStorageError("Download is outside the current tenant")
            key = key[len(prefix) :]
        token = make_resource_download_token(
            key,
            tenant_id=tenant_id,
            secret=self.signing_secret,
            expires_in_seconds=expires_in_seconds,
        )
        return f"/api/objects/{token}"
