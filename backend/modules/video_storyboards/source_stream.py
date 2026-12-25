"""A seekable read-only file over a stored object, for the demuxer.

The demuxer reads in small pieces (tens of KB) and seeks freely: a QuickTime
file written by a camera keeps its index at the end, so opening it reads the
tail before the media. Each miss fetches ``READ_AHEAD_BYTES`` from the range
reader, which keeps a sequential pass over a multi-gigabyte object to a few
hundred range reads while any seek still costs only one.
"""

from __future__ import annotations

import io

from backend.modules.object_storage.range_reader import RangeReader

READ_AHEAD_BYTES = 8 * 1024 * 1024


class RangeReaderStream(io.RawIOBase):
    def __init__(self, reader: RangeReader, read_ahead: int = READ_AHEAD_BYTES) -> None:
        if read_ahead <= 0:
            raise ValueError("read_ahead must be positive")
        self._reader = reader
        self._size = reader.size
        self._read_ahead = read_ahead
        self._position = 0
        self._buffer = b""
        self._buffer_start = 0

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def tell(self) -> int:
        return self._position

    def seek(self, offset: int, whence: int = io.SEEK_SET) -> int:
        if whence == io.SEEK_SET:
            position = offset
        elif whence == io.SEEK_CUR:
            position = self._position + offset
        elif whence == io.SEEK_END:
            position = self._size + offset
        else:
            raise ValueError(f"unsupported whence {whence}")
        if position < 0:
            raise ValueError("cannot seek before the start of the object")
        self._position = position
        return position

    def readinto(self, buffer) -> int:  # type: ignore[no-untyped-def]
        view = memoryview(buffer).cast("B")
        written = 0
        while written < len(view) and self._position < self._size:
            if not self._buffer_start <= self._position < self._buffer_start + len(self._buffer):
                self._fill(self._position)
            start = self._position - self._buffer_start
            count = min(len(view) - written, len(self._buffer) - start)
            view[written : written + count] = self._buffer[start : start + count]
            written += count
            self._position += count
        return written

    def read(self, size: int = -1) -> bytes:
        if size is None or size < 0:
            size = max(0, self._size - self._position)
        out = bytearray(size)
        count = self.readinto(out)
        return bytes(out[:count])

    def _fill(self, position: int) -> None:
        length = min(self._read_ahead, self._size - position)
        data = self._reader.read(position, length)
        if len(data) != length:
            raise OSError("the object read is incomplete")
        self._buffer = data
        self._buffer_start = position


__all__ = ["READ_AHEAD_BYTES", "RangeReaderStream"]
