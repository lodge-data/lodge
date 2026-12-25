"""Disk-backed source mapping and packed-array validation for public transforms."""

from __future__ import annotations

import json
import mmap
import tempfile
from typing import Any, BinaryIO, cast

from backend.core.network.projections.binary.constants import NETWORK_GRAPH_BINARY_MAGIC

_ARRAY_WIDTHS = {
    "float32": 4,
    "float64": 8,
    "uint32": 4,
    "uint16": 2,
    "int32": 4,
    "int16": 2,
    "uint8": 1,
}
_COPY_CHUNK_BYTES = 1024 * 1024


class SourceView:
    def __init__(
        self,
        view: memoryview,
        temporary: BinaryIO | None,
        mapped: mmap.mmap | None = None,
    ) -> None:
        self.view = view
        self.temporary = temporary
        self.mapped = mapped

    def __enter__(self) -> memoryview:
        return self.view

    def __exit__(self, *_: object) -> None:
        self.view.release()
        if self.mapped is not None:
            self.mapped.close()
        if self.temporary is not None:
            self.temporary.close()


def source_view(source: bytes | bytearray | memoryview | BinaryIO) -> SourceView:
    if isinstance(source, (bytes, bytearray, memoryview)):
        return SourceView(memoryview(source), None)
    temporary = tempfile.NamedTemporaryFile(mode="w+b")
    try:
        while True:
            chunk = source.read(_COPY_CHUNK_BYTES)
            if not chunk:
                break
            temporary.write(chunk)
        temporary.flush()
        if temporary.tell() == 0:
            raise RuntimeError("network graph binary artifact is empty")
        mapped = mmap.mmap(temporary.fileno(), 0, access=mmap.ACCESS_READ)
        return SourceView(memoryview(mapped), cast(BinaryIO, temporary), mapped)
    except BaseException:
        temporary.close()
        raise


def array_slices(
    payload: bytes | bytearray | memoryview,
) -> tuple[dict[str, Any], list[tuple[list[Any], memoryview]]]:
    view = memoryview(payload)
    minimum_size = len(NETWORK_GRAPH_BINARY_MAGIC) + 4
    if (
        len(view) < minimum_size
        or view[: len(NETWORK_GRAPH_BINARY_MAGIC)].tobytes() != NETWORK_GRAPH_BINARY_MAGIC
    ):
        raise RuntimeError("unsupported network graph binary artifact")
    header_size = int.from_bytes(
        view[len(NETWORK_GRAPH_BINARY_MAGIC) : minimum_size], "little"
    )
    header_start = minimum_size
    header_end = header_start + header_size
    if header_end > len(view):
        raise RuntimeError("truncated network graph binary artifact header")
    try:
        header = json.loads(view[header_start:header_end].tobytes())
    except (TypeError, ValueError, json.JSONDecodeError) as exc:
        raise RuntimeError("network graph binary header is invalid") from exc
    if not isinstance(header, dict):
        raise RuntimeError("network graph binary header is not an object")
    offset = align4(header_end)
    arrays: list[tuple[list[Any], memoryview]] = []
    raw_arrays = header.get("arrays") or []
    if not isinstance(raw_arrays, list):
        raise RuntimeError("network graph binary arrays are not a list")
    for raw_spec in raw_arrays:
        try:
            spec = list(raw_spec)
        except TypeError as exc:
            raise RuntimeError("invalid network graph binary array specification") from exc
        if len(spec) != 3:
            raise RuntimeError("invalid network graph binary array specification")
        array_type = str(spec[1])
        width = _ARRAY_WIDTHS.get(array_type)
        if width is None:
            raise RuntimeError(f"unsupported network graph array type: {array_type}")
        if array_type != "uint8":
            offset = align4(offset)
        try:
            element_count = int(spec[2])
        except (TypeError, ValueError, OverflowError) as exc:
            raise RuntimeError("network graph binary array length is invalid") from exc
        if element_count < 0:
            raise RuntimeError("network graph binary array length is invalid")
        byte_length = element_count * width
        end = offset + byte_length
        if end > len(view):
            raise RuntimeError("truncated network graph binary artifact")
        arrays.append((spec, view[offset:end]))
        offset = end
    return header, arrays


def align4(value: int) -> int:
    return value + ((4 - (value % 4)) % 4)


__all__ = ["SourceView", "align4", "array_slices", "source_view"]
