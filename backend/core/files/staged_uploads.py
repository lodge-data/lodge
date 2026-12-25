"""Object-storage staging for chunked file uploads.

A chunked upload lands as one object per part so no request ever holds
more than a chunk, and completion joins those parts into the single blob
a :class:`~backend.models.file_asset.FileAsset` points at.

Parts are read back one at a time through :class:`StagedPartsReader`, so
the join costs one chunk of memory regardless of how large the file is.
Releasing them is ordinary best-effort blob cleanup
(:func:`~backend.modules.object_storage.cleanup.purge_blob_keys` over
:func:`staged_part_keys`).
App-layer encryption streams directly into the storage provider through a
bounded pipe. Upload parts and the completed file live in object storage;
completion requires no local copy of the file.
"""

from __future__ import annotations

import io
import uuid

from backend.modules.object_storage.base import ObjectStorageBackend


def staged_part_key(*, project_id: uuid.UUID, session_id: uuid.UUID, index: int) -> str:
    """Key for one staged part.

    Zero-padded so the lexical order of the keys is the byte order of the
    file, which keeps a manual inspection of the prefix readable and
    makes a mis-ordered join visible rather than silent.
    """
    if index < 0:
        raise ValueError("staged part index must be non-negative")
    return f"uploads/{project_id}/{session_id}/{index:08d}.part"


def staged_part_keys(*, project_id: uuid.UUID, session_id: uuid.UUID, count: int) -> list[str]:
    return [
        staged_part_key(project_id=project_id, session_id=session_id, index=index)
        for index in range(count)
    ]


class StagedPartsReader(io.RawIOBase):
    """A single readable stream over an ordered list of staged parts.

    Each part is fetched only when the reader reaches it and is dropped
    once drained, so peak memory is one part rather than one file. Short
    reads are normal here -- a read never spans a part boundary -- which
    every consumer in the storage stack already handles, since that is
    also how an ordinary socket-backed stream behaves.
    """

    def __init__(self, storage: ObjectStorageBackend, keys: list[str]) -> None:
        self._storage = storage
        self._keys = list(keys)
        self._next_key = 0
        self._buffer = memoryview(b"")
        self._position = 0

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def tell(self) -> int:
        return self._position

    def seek(self, offset: int, whence: int = io.SEEK_SET) -> int:
        """Rewind to an absolute offset by re-reading from the first part.

        The malware scanner (``scan_stream``) needs a seekable source: it
        reads the whole stream, then restores the offset so the same bytes
        can be persisted. Parts are not kept after they drain, so a seek
        restarts at part zero and discards forward to the target. That is
        a second fetch of the parts, paid only when scanning is required.
        """
        if whence != io.SEEK_SET or offset < 0:
            raise ValueError("staged upload parts only support absolute forward offsets")
        if offset < self._position:
            self._next_key = 0
            self._buffer = memoryview(b"")
            self._position = 0
        while self._position < offset:
            if not self._fill():
                break
            skipped = min(offset - self._position, len(self._buffer))
            self._buffer = self._buffer[skipped:]
            self._position += skipped
        return self._position

    def _fill(self) -> bool:
        """Load the next part into the buffer; False once they run out."""
        while not self._buffer:
            if self._next_key >= len(self._keys):
                return False
            key = self._keys[self._next_key]
            self._next_key += 1
            self._buffer = memoryview(self._storage.get(key))
        return True

    def readinto(self, target: memoryview) -> int:  # type: ignore[override]
        if not self._fill():
            return 0
        wanted = min(len(target), len(self._buffer))
        target[:wanted] = self._buffer[:wanted]
        self._buffer = self._buffer[wanted:]
        self._position += wanted
        return wanted

    def readall(self) -> bytes:  # type: ignore[override]
        # ``read(-1)`` lands here, and draining every part into one buffer
        # would undo the whole point of streaming them. Nothing in the
        # storage stack asks for it -- every writer reads bounded slices --
        # so fail loudly rather than quietly loading a file of any size
        # into memory.
        raise ValueError("staged upload parts must be read in bounded slices")


__all__ = [
    "StagedPartsReader",
    "staged_part_key",
    "staged_part_keys",
]
