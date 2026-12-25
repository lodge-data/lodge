"""Binary wire format shared with ``d3_force_layout.mjs``.

The multilevel layout hands the Node force engine ~900k nodes and ~1.5M links
per refinement level. Encoded as JSON that is ~98 MB of text per call, and
building it materializes 2.4M throwaway Python dicts before Node builds 2.4M
more. The same graph is 26 MB of packed arrays that both sides address as typed
memory, so the transport costs a couple of buffer copies instead of a heap of
short-lived objects.

Layout (little-endian, every section 8-byte aligned):

    magic uint32 | version uint32 | graph_count uint32 | reserved uint32
    graph_count x 48-byte descriptors:
        node_count uint32 | link_count uint32 | iterations uint32
        reserved uint32 | alpha float64 | alpha_decay float64
        distance_max float64   (0 or non-finite means unbounded)
        theta float64          (Barnes-Hut opening angle; 0 keeps d3's default)
    then, per graph in order:
        seeds float64[node_count * 2]   x, y interleaved
        links int32[link_count * 2]     source, target interleaved

The response repeats the header with its own magic and then float64[n * 2]
coordinates per graph, in request order.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass
from typing import Any

import numpy as np

REQUEST_MAGIC = 0x4647444C  # "LDGF"
RESPONSE_MAGIC = 0x5047444C  # "LDGP"
PROTOCOL_VERSION = 1
_HEADER = struct.Struct("<IIII")
_GRAPH_HEADER = struct.Struct("<IIIIdddd")


class ForcePayloadError(ValueError):
    """The Node force engine answered with bytes this codec cannot read."""


@dataclass(frozen=True)
class ForceGraph:
    """One independent simulation: seeded positions plus its own link list."""

    seeds: np.ndarray
    links: np.ndarray
    iterations: int
    alpha: float = 1.0
    alpha_decay: float = 0.0228
    distance_max: float = 0.0
    theta: float = 0.0

    @property
    def node_count(self) -> int:
        return int(self.seeds.shape[0])

    @property
    def link_count(self) -> int:
        return int(self.links.shape[0])


def encode_force_request(graphs: list[ForceGraph]) -> bytes:
    """Pack independent graphs into one request for the Node runner."""

    sections: list[bytes] = [
        _HEADER.pack(REQUEST_MAGIC, PROTOCOL_VERSION, len(graphs), 0),
    ]
    for graph in graphs:
        sections.append(
            _GRAPH_HEADER.pack(
                graph.node_count,
                graph.link_count,
                max(0, int(graph.iterations)),
                0,
                float(graph.alpha),
                float(graph.alpha_decay),
                float(graph.distance_max),
                float(graph.theta),
            )
        )
    for graph in graphs:
        sections.append(_as_contiguous(graph.seeds, np.float64, 2).tobytes())
        sections.append(_as_contiguous(graph.links, np.int32, 2).tobytes())
    return b"".join(sections)


def decode_force_response(payload: bytes, graphs: list[ForceGraph]) -> list[np.ndarray]:
    """Split one response back into per-graph ``(n, 2)`` float64 coordinates."""

    if len(payload) < _HEADER.size:
        raise ForcePayloadError("force response truncated")
    magic, version, graph_count, _reserved = _HEADER.unpack_from(payload, 0)
    if magic != RESPONSE_MAGIC:
        raise ForcePayloadError("force response magic mismatch")
    if version != PROTOCOL_VERSION:
        raise ForcePayloadError(f"force response version {version}")
    if graph_count != len(graphs):
        raise ForcePayloadError(f"force response covered {graph_count} of {len(graphs)} graphs")
    expected = _HEADER.size + sum(graph.node_count for graph in graphs) * 16
    if len(payload) != expected:
        raise ForcePayloadError(f"force response was {len(payload)} bytes, expected {expected}")

    coordinates: list[np.ndarray] = []
    offset = _HEADER.size
    for graph in graphs:
        count = graph.node_count * 2
        block = np.frombuffer(payload, dtype=np.float64, count=count, offset=offset)
        coordinates.append(block.reshape(graph.node_count, 2).copy())
        offset += count * 8
    return coordinates


def _as_contiguous(values: np.ndarray, dtype: Any, columns: int) -> np.ndarray:
    array: np.ndarray = np.ascontiguousarray(values, dtype=dtype)
    if array.ndim != 2 or array.shape[1] != columns:
        raise ForcePayloadError(f"expected an (n, {columns}) array, got {array.shape}")
    return array


__all__ = [
    "ForceGraph",
    "ForcePayloadError",
    "PROTOCOL_VERSION",
    "REQUEST_MAGIC",
    "RESPONSE_MAGIC",
    "decode_force_response",
    "encode_force_request",
]
