from __future__ import annotations

import struct

import httpx
import pytest

from backend.core.ann_wire import parse_index_payload
from backend.models.knowledge.entity_embeddings import EMBEDDING_DIMENSION
from backend.modules.ontology.identity_resolution.candidates.remote_ann import (
    _IndexUploadStream,
    _pgvector_binary_to_little_endian,
)


def test_pgvector_binary_conversion_preserves_float32_values() -> None:
    values = [float(index) / 10 for index in range(EMBEDDING_DIMENSION)]
    encoded = struct.pack(f"!HH{EMBEDDING_DIMENSION}f", EMBEDDING_DIMENSION, 0, *values)

    converted = _pgvector_binary_to_little_endian(encoded)

    assert struct.unpack(f"<{EMBEDDING_DIMENSION}f", converted) == pytest.approx(values)


@pytest.mark.parametrize(
    "payload",
    [
        b"bad",
        struct.pack("!HH", EMBEDDING_DIMENSION - 1, 0),
        struct.pack("!HH", EMBEDDING_DIMENSION, 1),
        struct.pack("!HHf", EMBEDDING_DIMENSION, 0, 1.0),
    ],
)
def test_pgvector_binary_conversion_rejects_invalid_payloads(payload: bytes) -> None:
    with pytest.raises(ValueError, match="pgvector binary payload"):
        _pgvector_binary_to_little_endian(payload)


def test_index_upload_stream_preserves_wire_payload_and_content_length() -> None:
    vectors = bytearray(struct.pack("<6f", 1.0, 2.0, 3.0, 4.0, 5.0, 6.0))
    request = httpx.Request(
        "PUT",
        "http://m2.test/v1/vector-indexes/test",
        content=_IndexUploadStream(count=3, dimension=2, vector_bytes=vectors),
    )
    payload = b"".join(request.stream)

    count, dimension, vector_bytes = parse_index_payload(payload)
    assert (count, dimension, bytes(vector_bytes)) == (3, 2, bytes(vectors))
    assert request.headers["content-length"] == str(len(payload))
    assert "transfer-encoding" not in request.headers
