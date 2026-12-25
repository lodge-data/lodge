"""Exact logical byte reads with physical transfer accounting."""

from __future__ import annotations

import io
from typing import TYPE_CHECKING, Protocol

from backend.modules.object_storage.base import ObjectStorageError, validate_byte_range

if TYPE_CHECKING:
    from backend.modules.object_storage.base import ObjectStorageBackend


class RangeReader(Protocol):
    @property
    def size(self) -> int: ...

    @property
    def downloaded_bytes(self) -> int: ...

    def read(self, offset: int, length: int) -> bytes: ...


class PlainRangeReader:
    def __init__(self, backend: ObjectStorageBackend, key: str) -> None:
        self.backend = backend
        self.key = key
        self.size = backend.stored_size(key)
        self.downloaded_bytes = 0

    def read(self, offset: int, length: int) -> bytes:
        validate_byte_range(offset, length)
        if offset + length > self.size:
            raise ObjectStorageError("byte range exceeds object size")
        out = io.BytesIO()
        try:
            self.backend.download_range_to(self.key, out, offset=offset, length=length)
        finally:
            self.downloaded_bytes += out.tell()
        result = out.getvalue()
        if len(result) != length:
            raise ObjectStorageError("incomplete object byte range")
        return result
