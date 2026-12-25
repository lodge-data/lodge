"""Format helpers for inspecting token-scoped public graph artifacts.

Public artifacts are built by the worker seam in ``asset_graph.artifacts`` and
served by ``public_graph_delivery``.  This module contains only deterministic
format assertions used by tests and tooling; it never reads, builds, or
returns an artifact.
"""

from __future__ import annotations

import json
import struct
from typing import Any

from backend.core.network.projections.binary import NETWORK_GRAPH_BINARY_FORMAT
from backend.core.network.projections.binary.color_property import (
    NODE_COLOR_CODE_ARRAY,
    NODE_COLOR_VALUE_ARRAY,
)
from backend.core.network.projections.binary.constants import (
    COLOR_PROPERTY_HEADER_KEY,
    NETWORK_GRAPH_BINARY_MAGIC,
)
from backend.core.network.projections.binary.packing import (
    EDGE_EVIDENCE_CLASS_ARRAY,
    _pack_payload,
)
from backend.modules.asset_graph.artifacts.public_binary_headers import public_graph_header

_PUBLIC_STRIPPED_ARRAYS = frozenset(
    {EDGE_EVIDENCE_CLASS_ARRAY, NODE_COLOR_CODE_ARRAY, NODE_COLOR_VALUE_ARRAY}
)
_PUBLIC_STRIPPED_HEADER_KEYS = frozenset(
    {"project_id", "node_ids", "edge_ids", COLOR_PROPERTY_HEADER_KEY}
)
_ARRAY_WIDTHS = {
    "float32": 4,
    "float64": 8,
    "uint32": 4,
    "uint16": 2,
    "int32": 4,
    "int16": 2,
    "uint8": 1,
}


def _strip_internal_arrays(
    array_specs: list[Any], arrays: list[tuple[str, bytes]]
) -> tuple[list[Any], list[tuple[str, bytes]]]:
    kept_specs: list[Any] = []
    kept_arrays: list[tuple[str, bytes]] = []
    for spec, data in zip(array_specs, arrays):
        if spec[0] in _PUBLIC_STRIPPED_ARRAYS:
            continue
        kept_specs.append(spec)
        kept_arrays.append(data)
    return kept_specs, kept_arrays


def _public_header(source: dict[str, Any], **kwargs: Any) -> dict[str, Any]:
    return public_graph_header(source, **kwargs)


def _assert_public_safe(payload: bytes) -> bytes:
    header, _ = _unpack_payload(payload)
    leaked_headers = sorted(_PUBLIC_STRIPPED_HEADER_KEYS & set(header))
    leaked_arrays = sorted(
        {
            str(spec[0])
            for spec in header.get("arrays") or []
            if str(spec[0]) in _PUBLIC_STRIPPED_ARRAYS
        }
    )
    if leaked_headers or leaked_arrays:
        raise RuntimeError(
            "public network graph payload carries internal data: "
            f"headers={leaked_headers} arrays={leaked_arrays}"
        )
    return payload


def _unpack_payload(payload: bytes) -> tuple[dict[str, Any], list[tuple[str, bytes]]]:
    if payload[: len(NETWORK_GRAPH_BINARY_MAGIC)] != NETWORK_GRAPH_BINARY_MAGIC:
        raise RuntimeError("unsupported network graph binary artifact")
    header_size = struct.unpack_from("<I", payload, len(NETWORK_GRAPH_BINARY_MAGIC))[0]
    header_start = len(NETWORK_GRAPH_BINARY_MAGIC) + 4
    header_end = header_start + header_size
    header = json.loads(payload[header_start:header_end])
    offset = _align4(header_end)
    arrays: list[tuple[str, bytes]] = []
    for _, array_type, length in header.get("arrays") or []:
        width = _ARRAY_WIDTHS.get(array_type)
        if width is None:
            raise RuntimeError(f"unsupported network graph array type: {array_type}")
        if array_type != "uint8":
            offset = _align4(offset)
        end = offset + int(length) * width
        if end > len(payload):
            raise RuntimeError("truncated network graph binary artifact")
        arrays.append((array_type, payload[offset:end]))
        offset = end
    return header, arrays


def _align4(value: int) -> int:
    return value + ((4 - (value % 4)) % 4)


__all__ = [
    "NETWORK_GRAPH_BINARY_FORMAT",
    "_assert_public_safe",
    "_pack_payload",
    "_public_header",
    "_strip_internal_arrays",
    "_unpack_payload",
]
