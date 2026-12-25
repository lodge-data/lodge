"""Bounded, positional public graph artifact transformation tests."""

from __future__ import annotations

import io
import struct
import uuid
from dataclasses import dataclass

import pytest

from backend.core.network.projections.binary.packing import _pack_payload
from backend.core.network.projections.binary.public_format import _unpack_payload
from backend.core.network.projections.binary.public_transform import (
    PublicBinaryTransformCancelled,
    transform_public_payload_to_bytes,
)
from backend.core.network.projections.binary.queries import node_render_order


@dataclass
class _Row:
    entity_id: uuid.UUID
    canonical_name: str


class _Result:
    def __init__(self, rows: list[_Row]) -> None:
        self._rows = rows

    def yield_per(self, size: int) -> "_Result":
        assert size == 4096
        return self

    def __iter__(self):
        return iter(self._rows)

    def all(self):  # pragma: no cover - catches a regression if called
        raise AssertionError("full public transformation must not call Result.all()")


class _Scalar:
    def __init__(self, value: bool) -> None:
        self._value = value

    def scalar_one(self) -> bool:
        return self._value


class _Session:
    def __init__(
        self,
        rows: list[_Row],
        *,
        require_streaming: bool = False,
    ) -> None:
        self.rows = rows
        self.require_streaming = require_streaming
        self.planned = False
        self.foreign_probes = 0
        self.statements: list[str] = []

    def execute(self, *args, **_kwargs) -> _Result | _Scalar:
        if "entity_project_id IS NOT NULL" in str(args[0]):
            # The refusal probe for a projection holding another project's nodes.
            self.foreign_probes += 1
            return _Scalar(False)
        options = args[0].get_execution_options()
        if "stream_results" not in options:
            # The transaction-local plan setting issued before a stream.
            assert "cursor_tuple_fraction" in str(args[0])
            self.planned = True
            return _Result([])
        if self.require_streaming:
            assert self.planned, "a stream was opened before it was planned for the whole result"
            assert options["stream_results"] is True
            assert options["max_row_buffer"] == 4096
        self.statements.append(str(args[0]))
        return _Result(self.rows)


class _Codec:
    def encode_packed(self, entity_bytes: bytes) -> bytes:
        assert len(entity_bytes) == 16
        return b"X" + entity_bytes + b"Y" * 15


def _source(rows: list[_Row]) -> bytes:
    return _pack_payload(
        {
            "format": "lodge.network_projection.binary.v7",
            "node_id_encoding": "uuid16",
            "node_count": len(rows),
            "arrays": [
                ["node_uuid", "uint8", len(rows) * 16],
                ["node_x", "float32", len(rows)],
                ["edge_evidence_class", "uint8", 2],
            ],
        },
        [
            ("uint8", b"".join(row.entity_id.bytes for row in rows)),
            ("float32", b"\0\0\0\0" * len(rows)),
            ("uint8", b"\x01\x02"),
        ],
    )


def test_full_transform_streams_labels_and_arrays_without_result_all() -> None:
    rows = [
        _Row(uuid.uuid4(), "first"),
        _Row(uuid.uuid4(), 'second" quoted'),
    ]
    session = _Session(rows)
    payload = transform_public_payload_to_bytes(
        io.BytesIO(_source(rows)),
        mode="full",
        session=session,
        projection_id=uuid.uuid4(),
        codec=_Codec(),
        build_header=lambda header: dict(header),
    )

    # One probe refuses a graph holding another project's nodes before any read.
    assert session.foreign_probes == 1
    assert len(payload) == _packed_length(payload)
    header, arrays = _unpack_payload(payload)
    assert header["node_id_encoding"] == "opaque32"
    assert header["node_labels"] == ["first", 'second" quoted']
    assert header["arrays"] == [
        ["node_opaque", "uint8", 64],
        ["node_x", "float32", 2],
    ]
    assert arrays[0][1] == b"".join(b"X" + row.entity_id.bytes + b"Y" * 15 for row in rows)
    assert b"edge_evidence_class" not in payload


def test_full_transform_reports_bounded_progress() -> None:
    rows = [_Row(uuid.uuid4(), "first")]
    progress: list[tuple[str, int, int]] = []
    transform_public_payload_to_bytes(
        _source(rows),
        mode="full",
        session=_Session(rows),
        projection_id=uuid.uuid4(),
        codec=_Codec(),
        build_header=lambda header: dict(header),
        progress_callback=lambda stage, completed, total: progress.append(
            (stage, completed, total)
        ),
    )
    assert {stage for stage, _, _ in progress} == {"labels", "arrays", "node_ids"}
    assert progress[-1] == ("node_ids", 1, 1)


def test_the_label_statement_reads_only_open_records() -> None:
    """Labels are read over the same open-record filter the packed node read uses."""

    rows = [_Row(uuid.uuid4(), "first")]
    session = _Session(rows)

    transform_public_payload_to_bytes(
        _source(rows),
        mode="full",
        session=session,
        projection_id=uuid.uuid4(),
        codec=_Codec(),
        build_header=lambda header: dict(header),
    )

    assert "e.access_tuple_id IS NULL" in session.statements[-1]


def test_the_label_statement_orders_by_the_shared_node_render_order() -> None:
    """Labels are written positionally against ``row_number()`` over this
    expression, so the two have to come from one symbol, not two conventions."""

    rows = [_Row(uuid.uuid4(), "first")]
    session = _Session(rows)

    transform_public_payload_to_bytes(
        _source(rows),
        mode="full",
        session=session,
        projection_id=uuid.uuid4(),
        codec=_Codec(),
        build_header=lambda header: dict(header),
    )

    assert f"ORDER BY {node_render_order('pn.')}" in session.statements[-1]


def test_a_label_read_that_outruns_the_packed_nodes_fails_closed() -> None:
    """The invariant that caught the two halves disagreeing.

    When the label statement and the artifact statement filter differently,
    the surplus labels shift every node's name onto its neighbour. Publishing
    a shifted artifact would attach real names to the wrong opaque ids, so the
    transform refuses rather than emitting one.
    """

    packed = [_Row(uuid.uuid4(), "first")]
    with pytest.raises(RuntimeError, match="label count"):
        transform_public_payload_to_bytes(
            _source(packed),
            mode="full",
            session=_Session([*packed, _Row(uuid.uuid4(), "surplus")]),
            projection_id=uuid.uuid4(),
            codec=_Codec(),
            build_header=lambda header: dict(header),
        )


def test_a_label_read_that_falls_short_of_the_packed_nodes_fails_closed() -> None:
    packed = [_Row(uuid.uuid4(), "first"), _Row(uuid.uuid4(), "second")]
    with pytest.raises(RuntimeError, match="label count"):
        transform_public_payload_to_bytes(
            _source(packed),
            mode="full",
            session=_Session(packed[:1]),
            projection_id=uuid.uuid4(),
            codec=_Codec(),
            build_header=lambda header: dict(header),
        )


def test_full_transform_stops_before_publishing_when_cancelled() -> None:
    rows = [_Row(uuid.uuid4(), "first")]
    with pytest.raises(PublicBinaryTransformCancelled):
        transform_public_payload_to_bytes(
            _source(rows),
            mode="full",
            session=_Session(rows),
            projection_id=uuid.uuid4(),
            codec=_Codec(),
            build_header=lambda header: dict(header),
            cancel_check=lambda: True,
        )


def test_full_transform_rejects_mismatched_packed_node_count() -> None:
    rows = [_Row(uuid.uuid4(), "first")]
    source = _pack_payload(
        {
            "format": "lodge.network_projection.binary.v7",
            "node_id_encoding": "uuid16",
            "node_count": 2,
            "arrays": [["node_uuid", "uint8", 16]],
        },
        [("uint8", rows[0].entity_id.bytes)],
    )
    with pytest.raises(RuntimeError, match="identifier count"):
        transform_public_payload_to_bytes(
            source,
            mode="full",
            session=_Session(rows),
            projection_id=uuid.uuid4(),
            codec=_Codec(),
            build_header=lambda header: dict(header),
        )


def test_overview_transform_forwards_kept_arrays_from_stream() -> None:
    rows = [_Row(uuid.uuid4(), "unused")]
    payload = transform_public_payload_to_bytes(
        io.BytesIO(_source(rows)),
        mode="overview",
        session=_Session(rows),
        projection_id=uuid.uuid4(),
        build_header=lambda header: dict(header),
    )

    assert len(payload) == _packed_length(payload)
    header, arrays = _unpack_payload(payload)
    assert [spec[0] for spec in header["arrays"]] == ["node_uuid", "node_x"]
    assert [array_type for array_type, _ in arrays] == ["uint8", "float32"]


def _packed_length(payload: bytes) -> int:
    """Walk the packed format and return the exact final byte offset."""

    header, arrays = _unpack_payload(payload)
    offset = 12 + struct.unpack_from("<I", payload, 8)[0]
    offset += (4 - (offset % 4)) % 4
    for spec, (_array_type, data) in zip(header["arrays"], arrays):
        if spec[1] != "uint8":
            offset += (4 - (offset % 4)) % 4
        offset += len(data)
    return offset


def _timed_source(rows: list[_Row], windows: list[tuple[float, float]]) -> bytes:
    """A v9 source carrying one valid-time window per node."""

    return _pack_payload(
        {
            "format": "lodge.network_projection.binary.v9",
            "node_id_encoding": "uuid16",
            "node_count": len(rows),
            "arrays": [
                ["node_uuid", "uint8", len(rows) * 16],
                ["node_valid_from", "float64", len(rows)],
                ["node_valid_to", "float64", len(rows)],
            ],
        },
        [
            ("uint8", b"".join(row.entity_id.bytes for row in rows)),
            ("float64", struct.pack(f"<{len(rows)}d", *[w[0] for w in windows])),
            ("float64", struct.pack(f"<{len(rows)}d", *[w[1] for w in windows])),
        ],
    )


def test_windows_survive_when_nothing_is_denied() -> None:
    rows = [_Row(uuid.uuid4(), "first"), _Row(uuid.uuid4(), "second")]
    windows = [(1.0, 2.0), (3.0, 4.0)]
    payload = transform_public_payload_to_bytes(
        io.BytesIO(_timed_source(rows, windows)),
        mode="full",
        session=_Session(rows),
        projection_id=uuid.uuid4(),
        codec=_Codec(),
        build_header=lambda header: dict(header),
    )
    _header, arrays = _unpack_payload(payload)
    assert struct.unpack("<2d", arrays[1][1]) == (1.0, 3.0)
    assert struct.unpack("<2d", arrays[2][1]) == (2.0, 4.0)
