"""Object-storage adapter for a bounded, already-built source stream."""

from __future__ import annotations

import shutil
from typing import BinaryIO

from backend.modules.object_storage.base import ObjectStorageBackend


class StreamBackedStorage:
    """Delegate output operations while serving one source from a file stream."""

    def __init__(self, backend: ObjectStorageBackend, source: BinaryIO) -> None:
        self._backend = backend
        self._source = source

    def download_to(self, key: str, destination: BinaryIO) -> int:
        if key != "public-source-stream":
            return self._backend.download_to(key, destination)
        self._source.seek(0)
        shutil.copyfileobj(self._source, destination, length=1024 * 1024)
        position = destination.tell()
        destination.seek(0)
        return position

    def __getattr__(self, name: str):
        return getattr(self._backend, name)


__all__ = ["StreamBackedStorage"]
