"""Position deletes for DataTable snapshots, decoded once per delete file.

A snapshot's delete files are read before its first data file can be
filtered, and every reader of the snapshot needs the same positions. Delete
blobs are immutable (a new delete writes a new object key), so each file's
decoded positions are cached by its key and a snapshot's index is the union
of its files'. A new delete file costs one download, not a re-read of every
earlier one. Without this every read of a table with deletes re-downloaded
all of its delete files: the eight-instrument price history read fetched 48
delete blobs per request.
"""

from __future__ import annotations

import os
import threading
import uuid
from collections import OrderedDict
from collections.abc import Callable, Iterator, Mapping
from typing import TYPE_CHECKING, Any

from backend.models.tables.files import DataTableFile

if TYPE_CHECKING:
    import numpy as np
    import pyarrow as pa

# Decoded positions are int64 arrays, 8 bytes a deleted row. Set to 0 to disable.
_DELETE_POSITION_CACHE_BYTES = int(
    os.environ.get("LODGE_DELETE_POSITION_CACHE_BYTES", str(64 * 1024 * 1024))
)
_DELETE_POSITION_CACHE_MAX_ENTRIES = 1024
_FilePositions = dict[uuid.UUID, "np.ndarray"]
_delete_position_cache: OrderedDict[str, tuple[_FilePositions, int]] = OrderedDict()
_delete_position_cache_bytes = 0
_delete_position_cache_lock = threading.Lock()


class DeletePositionIndex(Mapping[uuid.UUID, "Any"]):
    """Read-only mapping of file UUIDs to sorted native delete positions."""

    def __init__(self, positions: Mapping[uuid.UUID, "Any"] | None = None) -> None:
        self._positions = dict(positions or {})

    def __getitem__(self, file_id: uuid.UUID) -> "Any":
        return self._positions[file_id]

    def __iter__(self) -> Iterator[uuid.UUID]:
        return iter(self._positions)

    def __len__(self) -> int:
        return len(self._positions)


def _delete_position_cache_clear() -> None:
    global _delete_position_cache_bytes
    with _delete_position_cache_lock:
        _delete_position_cache.clear()
        _delete_position_cache_bytes = 0


def _cached(key: str) -> _FilePositions | None:
    with _delete_position_cache_lock:
        entry = _delete_position_cache.get(key)
        if entry is None:
            return None
        _delete_position_cache.move_to_end(key)
        return entry[0]


def _remember(key: str, positions: _FilePositions) -> None:
    global _delete_position_cache_bytes
    size = sum(int(buffer.nbytes) for buffer in positions.values())
    if size > _DELETE_POSITION_CACHE_BYTES // 2:
        return
    with _delete_position_cache_lock:
        previous = _delete_position_cache.pop(key, None)
        if previous is not None:
            _delete_position_cache_bytes -= previous[1]
        _delete_position_cache[key] = (positions, size)
        _delete_position_cache_bytes += size
        while len(_delete_position_cache) > 1 and (
            _delete_position_cache_bytes > _DELETE_POSITION_CACHE_BYTES
            or len(_delete_position_cache) > _DELETE_POSITION_CACHE_MAX_ENTRIES
        ):
            _, (_evicted, evicted_size) = _delete_position_cache.popitem(last=False)
            _delete_position_cache_bytes -= evicted_size


def load_delete_positions(
    delete_files: list[DataTableFile], read_table: Callable[..., pa.Table]
) -> DeletePositionIndex:
    """Read delete files into sorted native position buffers.

    Delete-file parquets carry two columns: ``file_id`` (UUID
    string) and ``pos`` (BigInt). Multiple delete files can target the same
    data file; the union of their positions is what we apply. Positions stay
    in compact NumPy arrays rather than a Python int/set for every row.
    ``read_table(key, cache=False)`` fetches one delete blob.

    Position deletes that point at a data file we don't see in the
    active set (e.g. a delete file from a snapshot whose data has
    since been compacted away) are ignored — the implicit
    invariant is that delete files are themselves closed when
    their target file is closed."""
    import numpy as np

    from backend.core.middleware.tenant_context import get_tenant_id

    use_cache = _DELETE_POSITION_CACHE_BYTES > 0
    tenant = get_tenant_id()
    chunks: dict[uuid.UUID, list[np.ndarray]] = {}
    for f in delete_files:
        # Tenant-qualified for the same reason as the Arrow read cache: storage
        # prefixing must not be bypassable by a future key scheme.
        key = f"{tenant}:{f.parquet_object_key}"
        positions = _cached(key) if use_cache else None
        if positions is None:
            positions = _decode(read_table(f.parquet_object_key, cache=False))
            if use_cache:
                _remember(key, positions)
        for fid, buffer in positions.items():
            chunks.setdefault(fid, []).append(buffer)
    return DeletePositionIndex(
        {
            fid: buffers[0] if len(buffers) == 1 else _frozen(np.unique(np.concatenate(buffers)))
            for fid, buffers in chunks.items()
        }
    )


def _frozen(buffer: np.ndarray) -> np.ndarray:
    # Cached buffers are shared by every reader of the file.
    buffer.flags.writeable = False
    return buffer


def _decode(arrow_table: pa.Table) -> _FilePositions:
    """One delete file's positions, sorted and unique per target data file."""
    import numpy as np

    chunks: dict[uuid.UUID, list[np.ndarray]] = {}
    # Decode only one bounded chunk of identifiers at a time. UUID keys
    # are necessarily Python objects, but positions never become Python
    # ints and no per-row container survives this loop.
    for offset in range(0, arrow_table.num_rows, 65_536):
        size = min(65_536, arrow_table.num_rows - offset)
        file_ids = arrow_table["file_id"].slice(offset, size).to_pylist()
        poses = np.asarray(
            arrow_table["pos"].slice(offset, size).to_numpy(zero_copy_only=False),
            dtype=np.int64,
        )
        row_indexes: dict[uuid.UUID, list[int]] = {}
        for index, fid_value in enumerate(file_ids):
            try:
                fid = uuid.UUID(fid_value) if isinstance(fid_value, str) else fid_value
                if not isinstance(fid, uuid.UUID):
                    raise TypeError
            except (ValueError, TypeError):
                # Malformed delete row — skip silently rather than
                # poisoning the read for the entire DataTable.
                continue
            row_indexes.setdefault(fid, []).append(index)
        for fid, indexes in row_indexes.items():
            chunks.setdefault(fid, []).append(poses[indexes])
    return {fid: _frozen(np.unique(np.concatenate(buffers))) for fid, buffers in chunks.items()}


__all__ = ["DeletePositionIndex", "_delete_position_cache_clear", "load_delete_positions"]
