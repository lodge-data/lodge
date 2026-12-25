"""Compact binary wire format for batched remote embedding search."""

from __future__ import annotations

import struct
from collections.abc import Iterator
from dataclasses import dataclass

INDEX_MAGIC = b"LANNIDX1"
RESULT_MAGIC = b"LANNRES1"
INDEX_HEADER = struct.Struct("<8sIH")
RESULT_HEADER = struct.Struct("<8sII")
PAIR_RECORD = struct.Struct("<IIf")
INDEX_RECORD = struct.Struct("<I")


@dataclass(frozen=True)
class AnnSearchResult:
    pairs: list[tuple[int, int, float]]
    saturated_indices: set[int]


def index_payload(*, count: int, dimension: int, vector_bytes: bytes) -> bytes:
    expected = count * dimension * 4
    if len(vector_bytes) != expected:
        raise ValueError(f"expected {expected} vector bytes, received {len(vector_bytes)}")
    return INDEX_HEADER.pack(INDEX_MAGIC, count, dimension) + vector_bytes


def parse_index_payload(payload: bytes) -> tuple[int, int, memoryview]:
    if len(payload) < INDEX_HEADER.size:
        raise ValueError("ANN index payload is truncated")
    magic, count, dimension = INDEX_HEADER.unpack_from(payload)
    if magic != INDEX_MAGIC:
        raise ValueError("ANN index payload has invalid magic")
    vectors = memoryview(payload)[INDEX_HEADER.size :]
    expected = count * dimension * 4
    if len(vectors) != expected:
        raise ValueError(f"ANN index payload expected {expected} vector bytes")
    return count, dimension, vectors


def result_payload(pairs: list[tuple[int, int, float]], saturated_indices: set[int]) -> bytes:
    payload = bytearray(RESULT_HEADER.pack(RESULT_MAGIC, len(pairs), len(saturated_indices)))
    for source_index, target_index, distance in pairs:
        payload.extend(PAIR_RECORD.pack(source_index, target_index, distance))
    for source_index in sorted(saturated_indices):
        payload.extend(INDEX_RECORD.pack(source_index))
    return bytes(payload)


def parse_result_payload(payload: bytes) -> AnnSearchResult:
    pairs = list(iter_result_pairs(payload))
    return AnnSearchResult(
        pairs=pairs,
        saturated_indices=result_saturated_indices(payload),
    )


def iter_result_pairs(payload: bytes) -> Iterator[tuple[int, int, float]]:
    pair_count, _saturated_count = _result_counts(payload)
    pair_end = RESULT_HEADER.size + pair_count * PAIR_RECORD.size
    yield from PAIR_RECORD.iter_unpack(payload[RESULT_HEADER.size:pair_end])


def result_saturated_indices(payload: bytes) -> set[int]:
    pair_count, saturated_count = _result_counts(payload)
    offset = RESULT_HEADER.size + pair_count * PAIR_RECORD.size
    return {
        INDEX_RECORD.unpack_from(payload, offset + index * INDEX_RECORD.size)[0]
        for index in range(saturated_count)
    }


def _result_counts(payload: bytes) -> tuple[int, int]:
    if len(payload) < RESULT_HEADER.size:
        raise ValueError("ANN result payload is truncated")
    magic, pair_count, saturated_count = RESULT_HEADER.unpack_from(payload)
    if magic != RESULT_MAGIC:
        raise ValueError("ANN result payload has invalid magic")
    expected = RESULT_HEADER.size + pair_count * PAIR_RECORD.size + saturated_count * 4
    if len(payload) != expected:
        raise ValueError(f"ANN result payload expected {expected} bytes")
    return pair_count, saturated_count
