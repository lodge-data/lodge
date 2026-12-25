"""Bounded transformation of internal graph artifacts for public embeds.

The internal full artifact is a packed binary stream.  A public full artifact
changes only the node-id array and the labels, while omitting a small set of
internal arrays.  Keeping that operation stream-oriented matters: unpacking
every array into ``bytes`` and then repacking it doubles the peak resident set
for a million-node graph before the response layer has even started.

This module deliberately owns build/transform only.  It writes to a seekable
destination in bounded chunks; the public route may later stream that
destination without changing the transformation contract.
"""

from __future__ import annotations

import json
import struct
import tempfile
import uuid
from dataclasses import dataclass
from typing import Any, BinaryIO, Callable, Protocol, cast

from sqlmodel import Session

from backend.core.network.projections.binary.constants import NETWORK_GRAPH_BINARY_MAGIC
from backend.core.network.projections.binary.public_transform_queries import (
    full_projection_node_labels_sql,
    refuse_foreign_projection,
)
from backend.core.network.projections.binary.public_transform_source import (
    array_slices,
    source_view,
)
from backend.core.network.projections.binary.streaming_queries import stream_full_read

_COPY_CHUNK_BYTES = 1024 * 1024
_NODE_UUID_WIDTH = 16
_OPAQUE_NODE_WIDTH = 32
_SPOOL_MAX_BYTES = 8 * 1024 * 1024


class PublicBinaryNodeCodec(Protocol):
    def encode_packed(self, entity_bytes: bytes) -> bytes: ...


class PublicBinaryTransformCancelled(RuntimeError):
    """Raised when a queued public-artifact build is cooperatively cancelled."""


@dataclass(frozen=True)
class PublicTransformResult:
    """Exact output facts known while the packed stream is being written."""

    size: int
    node_count: int
    edge_count: int


def transform_public_payload_to_stream(
    source: bytes | bytearray | memoryview | BinaryIO,
    destination: BinaryIO,
    *,
    mode: str,
    session: Session,
    projection_id: uuid.UUID,
    codec: PublicBinaryNodeCodec | None = None,
    build_header: Callable[[dict[str, Any]], dict[str, Any]],
    progress_callback: Callable[[str, int, int], None] | None = None,
    cancel_check: Callable[[], bool] | None = None,
) -> PublicTransformResult:
    """Transform ``source`` into ``destination`` and return exact output facts.

    ``source`` may be a byte string from the current artifact cache or a
    readable stream from a streaming cache.  Stream sources are spooled to
    disk because packed arrays are positional and the source header must be
    validated before any output is committed.  Array bytes are never
    materialized as whole-array Python objects.
    """

    if mode not in {"overview", "full"}:
        raise ValueError(f"unsupported public binary mode: {mode!r}")
    if mode == "full" and codec is None:
        raise ValueError("full public graph transformation requires a node codec")
    refuse_foreign_projection(session, projection_id)

    with source_view(source) as source_data:
        source_header, source_arrays = array_slices(source_data)
        try:
            public_header = build_header(source_header)
            if mode == "overview":
                return _write_overview(
                    destination,
                    public_header=public_header,
                    source_arrays=source_arrays,
                    progress_callback=progress_callback,
                    cancel_check=cancel_check,
                )
            return _write_full(
                destination,
                public_header=public_header,
                source_header=source_header,
                source_arrays=source_arrays,
                session=session,
                projection_id=projection_id,
                codec=codec,  # type: ignore[arg-type]
                progress_callback=progress_callback,
                cancel_check=cancel_check,
            )
        finally:
            for _, data in source_arrays:
                data.release()


def transform_public_payload_to_bytes(
    source: bytes | bytearray | memoryview | BinaryIO,
    *,
    mode: str,
    session: Session,
    projection_id: uuid.UUID,
    codec: PublicBinaryNodeCodec | None = None,
    build_header: Callable[[dict[str, Any]], dict[str, Any]],
    progress_callback: Callable[[str, int, int], None] | None = None,
    cancel_check: Callable[[], bool] | None = None,
) -> bytes:
    """Compatibility wrapper for callers whose response API still returns bytes."""

    with tempfile.SpooledTemporaryFile(max_size=_SPOOL_MAX_BYTES, mode="w+b") as output:
        transform_public_payload_to_stream(
            source,
            cast(BinaryIO, output),
            mode=mode,
            session=session,
            projection_id=projection_id,
            codec=codec,
            build_header=build_header,
            progress_callback=progress_callback,
            cancel_check=cancel_check,
        )
        output.seek(0)
        return output.read()


def _write_overview(
    destination: BinaryIO,
    *,
    public_header: dict[str, Any],
    source_arrays: list[tuple[list[Any], memoryview]],
    progress_callback: Callable[[str, int, int], None] | None,
    cancel_check: Callable[[], bool] | None,
) -> PublicTransformResult:
    kept = [(spec, data) for spec, data in source_arrays if spec[0] not in _stripped_array_names()]
    public_header["arrays"] = [spec for spec, _ in kept]
    _write_header(destination, public_header)
    output_offset = destination.tell()
    total_bytes = sum(len(data) for _, data in kept)
    completed = 0
    for spec, data in kept:
        output_offset = _write_array(
            destination,
            output_offset,
            spec[1],
            data,
            progress_callback=progress_callback,
            cancel_check=cancel_check,
            completed=completed,
            total=total_bytes,
        )
        completed += len(data)
    return PublicTransformResult(
        size=destination.tell(),
        node_count=int(public_header.get("node_count") or 0),
        edge_count=int(public_header.get("edge_count") or 0),
    )


def _write_full(
    destination: BinaryIO,
    *,
    public_header: dict[str, Any],
    source_header: dict[str, Any],
    source_arrays: list[tuple[list[Any], memoryview]],
    session: Session,
    projection_id: uuid.UUID,
    codec: PublicBinaryNodeCodec,
    progress_callback: Callable[[str, int, int], None] | None,
    cancel_check: Callable[[], bool] | None,
) -> PublicTransformResult:
    if source_header.get("node_id_encoding") != "uuid16":
        raise RuntimeError("network graph binary artifact has no packed node identifiers")
    if not source_arrays or source_arrays[0][0][0] != "node_uuid":
        raise RuntimeError("network graph binary node identifier array is missing")

    node_spec, raw_node_ids = source_arrays[0]
    packed_node_count = int(source_header.get("node_count") or 0)
    if packed_node_count < 0:
        raise RuntimeError("network graph binary node count is invalid")
    expected_bytes = packed_node_count * _NODE_UUID_WIDTH
    if node_spec[1] != "uint8" or int(node_spec[2]) != expected_bytes:
        raise RuntimeError("network graph binary node identifier count is inconsistent")
    if len(raw_node_ids) != expected_bytes:
        raise RuntimeError("network graph binary node identifier payload is inconsistent")

    stripped = _stripped_array_names()
    kept_specs = [spec for spec, _ in source_arrays[1:] if spec[0] not in stripped]
    public_header["interaction_ready"] = True
    public_header["node_id_encoding"] = "opaque32"
    public_header["arrays"] = [
        ["node_opaque", "uint8", packed_node_count * _OPAQUE_NODE_WIDTH],
        *kept_specs,
    ]
    # Labels are written into the JSON object one at a time.  This preserves
    # positional semantics without constructing a million-element list.
    public_header.pop("node_labels", None)
    _write_header_with_labels(
        destination,
        public_header,
        session=session,
        projection_id=projection_id,
        packed_node_count=packed_node_count,
        progress_callback=progress_callback,
        cancel_check=cancel_check,
    )
    output_offset = destination.tell()
    opaque_chunk = bytearray()
    completed_nodes = 0
    for offset in range(0, len(raw_node_ids), _NODE_UUID_WIDTH):
        _check_cancel(cancel_check)
        encoded = codec.encode_packed(bytes(raw_node_ids[offset : offset + _NODE_UUID_WIDTH]))
        if len(encoded) != _OPAQUE_NODE_WIDTH:
            raise RuntimeError("public graph node codec returned an invalid identifier")
        opaque_chunk.extend(encoded)
        completed_nodes += 1
        if progress_callback is not None and completed_nodes % 4096 == 0:
            progress_callback("node_ids", completed_nodes, packed_node_count)
        if len(opaque_chunk) >= _COPY_CHUNK_BYTES:
            output_offset = _write_array_bytes(destination, output_offset, "uint8", opaque_chunk)
            opaque_chunk.clear()
    if opaque_chunk:
        output_offset = _write_array_bytes(destination, output_offset, "uint8", opaque_chunk)

    total_bytes = sum(len(data) for spec, data in source_arrays[1:] if spec[0] not in stripped)
    completed = 0
    for spec, data in source_arrays[1:]:
        if spec[0] in stripped:
            continue
        output_offset = _write_array(
            destination,
            output_offset,
            spec[1],
            data,
            progress_callback=progress_callback,
            cancel_check=cancel_check,
            completed=completed,
            total=total_bytes,
        )
        completed += len(data)
    if progress_callback is not None:
        progress_callback("node_ids", packed_node_count, packed_node_count)
    return PublicTransformResult(
        size=destination.tell(),
        node_count=packed_node_count,
        edge_count=int(public_header.get("edge_count") or 0),
    )


def _write_header(destination: BinaryIO, header: dict[str, Any]) -> int:
    header_bytes = json.dumps(header, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    if len(header_bytes) > 0xFFFFFFFF:
        raise RuntimeError("network graph binary header exceeds the 32-bit format limit")
    destination.write(NETWORK_GRAPH_BINARY_MAGIC)
    destination.write(struct.pack("<I", len(header_bytes)))
    destination.write(header_bytes)
    destination.write(b" " * _padding(len(header_bytes)))
    return destination.tell()


def _write_header_with_labels(
    destination: BinaryIO,
    header: dict[str, Any],
    *,
    session: Session,
    projection_id: uuid.UUID,
    packed_node_count: int,
    progress_callback: Callable[[str, int, int], None] | None,
    cancel_check: Callable[[], bool] | None,
) -> int:
    # ``json.dumps`` handles all ordinary header values and gives us a valid
    # object prefix.  The final brace is replaced with the streamed label
    # member; the arrays member is already present in ``header``.  The header
    # size is patched after the labels are written, so the labels themselves
    # never accumulate in a Python list or bytearray.
    prefix = json.dumps(header, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    if not prefix.endswith(b"}"):
        raise RuntimeError("network graph binary header is not an object")
    destination.write(NETWORK_GRAPH_BINARY_MAGIC)
    size_position = destination.tell()
    destination.write(b"\0\0\0\0")
    header_start = destination.tell()
    destination.write(prefix[:-1])
    destination.write(b',"node_labels":[')
    seen = 0
    label_query = full_projection_node_labels_sql()
    result = stream_full_read(
        session, label_query, {"projection_id": projection_id}, chunk=4096
    ).yield_per(4096)
    for row in result:
        _check_cancel(cancel_check)
        if seen:
            destination.write(b",")
        # A denied entity never reaches this loop -- the label query excludes it
        # exactly as the source builder did, so every row here owns an array
        # slot. An empty name is a data gap rather than a policy decision and
        # must not borrow redaction's vocabulary.
        label = str(row.canonical_name or "[unnamed]")
        destination.write(json.dumps(label, ensure_ascii=False).encode("utf-8"))
        seen += 1
        if progress_callback is not None and seen % 4096 == 0:
            progress_callback("labels", seen, packed_node_count)
        if seen > packed_node_count:
            # Naming both sides matters: this fires when the label statement
            # and the artifact statement filter differently, and the numbers
            # say which one kept the extra rows.
            raise RuntimeError(
                "network graph node label count is inconsistent: the label read "
                f"passed {packed_node_count} packed nodes"
            )
    if seen != packed_node_count:
        raise RuntimeError(
            "network graph node label count is inconsistent: "
            f"{seen} labels for {packed_node_count} packed nodes"
        )
    if progress_callback is not None:
        progress_callback("labels", seen, packed_node_count)
    destination.write(b"]}")
    header_size = destination.tell() - header_start
    if header_size > 0xFFFFFFFF:
        raise RuntimeError("network graph binary header exceeds the 32-bit format limit")
    end_position = destination.tell()
    destination.seek(size_position)
    destination.write(struct.pack("<I", header_size))
    destination.seek(end_position)
    destination.write(b" " * _padding(header_size))
    return destination.tell()


def _write_array(
    destination: BinaryIO,
    output_offset: int,
    array_type: str,
    data: memoryview,
    *,
    progress_callback: Callable[[str, int, int], None] | None,
    cancel_check: Callable[[], bool] | None,
    completed: int,
    total: int,
) -> int:
    output_offset += _write_padding(destination, output_offset, array_type)
    for start in range(0, len(data), _COPY_CHUNK_BYTES):
        _check_cancel(cancel_check)
        chunk = data[start : start + _COPY_CHUNK_BYTES]
        destination.write(chunk)
        if progress_callback is not None:
            progress_callback("arrays", completed + min(start + len(chunk), len(data)), total)
    return output_offset + len(data)


def _write_array_bytes(
    destination: BinaryIO,
    output_offset: int,
    array_type: str,
    data: bytes | bytearray,
) -> int:
    output_offset += _write_padding(destination, output_offset, array_type)
    destination.write(data)
    return output_offset + len(data)


def _write_padding(destination: BinaryIO, output_offset: int, array_type: str) -> int:
    padding = 0 if array_type == "uint8" else _padding(output_offset)
    if padding:
        destination.write(b"\0" * padding)
    return padding


def _stripped_array_names() -> frozenset[str]:
    # Import lazily so this helper remains independent of the public module's
    # policy/header implementation and its tests can use synthetic formats.
    from backend.core.network.projections.binary.color_property import (
        NODE_COLOR_CODE_ARRAY,
        NODE_COLOR_VALUE_ARRAY,
    )
    from backend.core.network.projections.binary.packing import EDGE_EVIDENCE_CLASS_ARRAY

    return frozenset({EDGE_EVIDENCE_CLASS_ARRAY, NODE_COLOR_CODE_ARRAY, NODE_COLOR_VALUE_ARRAY})


def _padding(value: int) -> int:
    return (4 - (value % 4)) % 4


def _check_cancel(cancel_check: Callable[[], bool] | None) -> None:
    if cancel_check is not None and cancel_check():
        raise PublicBinaryTransformCancelled("public graph artifact build cancelled")


__all__ = [
    "PublicBinaryNodeCodec",
    "PublicBinaryTransformCancelled",
    "PublicTransformResult",
    "transform_public_payload_to_bytes",
    "transform_public_payload_to_stream",
]
