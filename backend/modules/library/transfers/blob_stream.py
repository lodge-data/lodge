"""Bounded object-copy reads with cancellation and rollback compensation."""

from __future__ import annotations

import io
from collections.abc import Callable
from contextlib import AbstractContextManager, nullcontext
from contextvars import copy_context

from sqlmodel import Session

from backend.modules.object_storage import get_object_storage
from backend.modules.object_storage.range_reader import RangeReader
from backend.modules.object_storage.streaming import verify_upload
from backend.modules.object_storage.transaction_writes import track_transaction_writes

CHUNK_BYTES = 8 * 1024 * 1024


class ObjectReadStream(io.RawIOBase):
    """A complete seekable object stream; callers choose their own read size."""

    def __init__(self, reader: RangeReader, checkpoint: Callable[[], None]) -> None:
        self.reader, self.checkpoint, self.position = reader, checkpoint, 0
        self._context = copy_context()

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def tell(self) -> int:
        return self.position

    def seek(self, offset: int, whence: int = io.SEEK_SET) -> int:
        position = offset + (
            self.position
            if whence == io.SEEK_CUR
            else self.reader.size
            if whence == io.SEEK_END
            else 0
        )
        if whence not in (io.SEEK_SET, io.SEEK_CUR, io.SEEK_END) or position < 0:
            raise ValueError("Invalid object stream seek")
        self.position = position
        return position

    def readinto(self, buffer) -> int:
        # Cloud multipart SDKs may read on their own threads. Restore only the
        # scope captured when this admitted transfer stream was constructed.
        return self._context.copy().run(self._readinto, buffer)

    def _readinto(self, buffer) -> int:
        size = min(CHUNK_BYTES, len(buffer), max(0, self.reader.size - self.position))
        if size == 0:
            return 0
        self.checkpoint()
        data = self.reader.read(self.position, size)
        if len(data) != size:
            raise IOError("The object read is incomplete")
        buffer[:size] = data
        self.position += size
        return size


def copy_blob(
    session: Session,
    source_key: str,
    target_key: str,
    content_type: str,
    checkpoint: Callable[[], None],
    *,
    source_scope: AbstractContextManager[object] | None = None,
    target_scope: AbstractContextManager[object] | None = None,
) -> int:
    """Stream ``source_key`` into ``target_key``; returns the bytes written.

    Storage keys are scoped per tenant from the ambient storage context. A copy
    between tenants opens the source under ``source_scope`` and writes under
    ``target_scope``: the read stream keeps the context it was built in, so its
    reads stay the source's while the write is the target's.
    """
    storage = get_object_storage()
    with source_scope or nullcontext():
        reader = storage.range_reader(source_key)
        raw = ObjectReadStream(reader, checkpoint)
    with target_scope or nullcontext():
        session.connection()  # Establish the transaction before tracking its write.
        track_transaction_writes(session, [target_key])
        with io.BufferedReader(raw, CHUNK_BYTES) as stream:
            result = storage.put(target_key, stream, content_type=content_type)
        return verify_upload(storage, target_key, result, reader.size)
