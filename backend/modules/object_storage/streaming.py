"""Keep admission and cancellation context while cloud providers consume streams."""

from __future__ import annotations

import io
from collections.abc import Callable
from contextvars import copy_context

from backend.modules.object_storage.base import ObjectStorageBackend, StoredObject


class StreamSizeMismatchError(IOError):
    """A declared stream length does not match its complete bytes."""


class SizedStream(io.RawIOBase):
    """Borrow a known-length stream without seeking or storing its payload."""

    def __init__(self, source, size: int) -> None:
        if size < 0:
            raise ValueError("Stream length must be nonnegative")
        self.source, self.size, self.consumed = source, size, 0

    @property
    def remaining_size(self) -> int:
        return self.size - self.consumed

    def readable(self) -> bool:
        return True

    def read(self, size: int = -1) -> bytes:
        data = self.source.read(8 * 1024 * 1024 if size < 0 else size)
        self.consumed += len(data)
        if self.consumed > self.size or (size != 0 and not data and self.consumed != self.size):
            raise StreamSizeMismatchError("Upload stream does not match its declared length")
        return data

    def verify_complete(self) -> None:
        if self.consumed != self.size or self.read(1):
            raise StreamSizeMismatchError("Storage did not consume the complete upload stream")


def remaining_stream_size(stream) -> int | None:
    if isinstance(stream, SizedStream):
        return stream.remaining_size
    try:
        start = stream.tell()
        stream.seek(0, io.SEEK_END)
        remaining = stream.tell() - start
        stream.seek(start)
        return remaining
    except (AttributeError, OSError):
        return None


class CheckedFile(io.RawIOBase):
    """Borrow a file, checking its captured scope for each bounded provider read."""

    def __init__(self, stream, checkpoint: Callable[[], None]) -> None:
        self.stream, self.checkpoint = stream, checkpoint
        self._context = copy_context()

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return self.stream.seekable()

    def tell(self) -> int:
        return self.stream.tell()

    def seek(self, offset: int, whence: int = io.SEEK_SET) -> int:
        return self.stream.seek(offset, whence)

    def readinto(self, buffer) -> int:
        return self._context.copy().run(self._readinto, buffer)

    def _readinto(self, buffer) -> int:
        self.checkpoint()
        return self.stream.readinto(buffer)


def verify_upload(
    storage: ObjectStorageBackend, key: str, result: StoredObject, expected: int
) -> int:
    if result.key != key:
        raise IOError("The stored object is incomplete")
    # S3/Azure deliberately return -1 for streams. Probe only that immutable
    # destination key, through the same tenant/encryption wrappers.
    size = result.size if result.size >= 0 else storage.range_reader(key).size
    if size != expected:
        raise IOError("The stored object is incomplete")
    return size
