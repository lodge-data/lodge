"""Read selected Parquet columns through authenticated object byte ranges."""

from __future__ import annotations

import io
from typing import Any


class _SeekableRangeFile(io.RawIOBase):
    def __init__(self, reader: Any) -> None:
        self.reader = reader
        self.length = reader.size
        self.position = 0

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def tell(self) -> int:
        return self.position

    def seek(self, offset: int, whence: int = io.SEEK_SET) -> int:
        if whence == io.SEEK_CUR:
            offset += self.position
        elif whence == io.SEEK_END:
            offset += self.length
        elif whence != io.SEEK_SET:
            raise ValueError("Invalid seek origin")
        if offset < 0:
            raise ValueError("Negative seek position")
        self.position = offset
        return offset

    def read(self, size: int = -1) -> bytes:
        remaining = max(0, self.length - self.position)
        size = remaining if size < 0 else min(size, remaining)
        result = self.reader.read(self.position, size) if size else b""
        self.position += len(result)
        return result


def read_projected_parquet(backend: Any, key: str, columns: list[str]) -> Any:
    """Preserve physical positions and per-file schemas; only omit unused columns.

    Legacy encrypted envelopes require full authentication. Their provider
    signals that with NotImplementedError; all other IO/auth failures propagate.
    """
    import pyarrow.parquet as pq

    def decode(source: Any) -> Any:
        # ``pre_buffer`` makes pyarrow plan the column chunks it needs for a
        # row group and fetch them as a few coalesced ranges instead of one
        # read per page. Over an authenticated object store every read is an
        # HTTP request: a 40-row-group file went from 81 requests to 2, and
        # the market time-series read that timed out the gateway (hundreds of
        # requests per pass, two passes) is the same file shape. Unused
        # columns are still skipped -- coalescing only bridges small holes.
        with pq.ParquetFile(source, pre_buffer=True) as parquet:
            requested = {column.casefold() for column in columns}
            present = [name for name in parquet.schema_arrow.names if name.casefold() in requested]
            # DuckDB cannot register a zero-column Arrow relation. Keep one
            # physical column when this file predates every requested field;
            # UNION ALL BY NAME then supplies the same missing-value NULLs.
            if not present:
                present = parquet.schema_arrow.names[:1]
            return parquet.read(columns=present, use_threads=False)

    try:
        with _SeekableRangeFile(backend.range_reader(key)) as source:
            return decode(source)
    except NotImplementedError:
        return decode(io.BytesIO(backend.get(key)))


def read_projected_parquet_blob(key: str, columns: list[str]) -> Any:
    from backend.core.tables.storage.parquet import ParquetIOError, _get_backend

    try:
        return read_projected_parquet(_get_backend(), key, columns)
    except Exception as exc:
        raise ParquetIOError("Projected Parquet read failed; see server logs.") from exc
