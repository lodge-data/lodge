from __future__ import annotations

import uuid

import pytest
from fastapi import HTTPException

from backend.api.files.common import parse_byte_range, stream_blob


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        ("bytes=0-3", (0, 3)),
        ("bytes=4-", (4, 9)),
        ("bytes=-4", (6, 9)),
        ("bytes=0-99", (0, 9)),
    ],
)
def test_parse_byte_range(header: str, expected: tuple[int, int]) -> None:
    assert parse_byte_range(header, 10) == expected


@pytest.mark.parametrize(
    "header",
    ["bytes=", "bytes=8-2", "bytes=10-", "items=0-2", "bytes=0-1,4-5", "bytes=0-" + "9" * 5000],
)
def test_rejects_invalid_or_multipart_ranges(header: str) -> None:
    with pytest.raises(HTTPException) as exc_info:
        parse_byte_range(header, 10)

    assert exc_info.value.status_code == 416
    assert exc_info.value.headers == {"Content-Range": "bytes */10"}


class _Reader:
    size = 10

    def __init__(self, calls: list[tuple[int, int]]) -> None:
        self.calls = calls

    def read(self, offset: int, length: int) -> bytes:
        self.calls.append((offset, length))
        return b"0123456789"[offset : offset + length]


def _storage(calls: list[tuple[int, int]]):
    class Storage:
        def range_reader(self, key: str) -> _Reader:
            assert key == "files/video.mp4"
            return _Reader(calls)

    return Storage()


def test_range_stream_reads_only_the_range_in_bounded_chunks(monkeypatch) -> None:
    calls: list[tuple[int, int]] = []
    monkeypatch.setattr("backend.api.files.common.get_object_storage", lambda: _storage(calls))
    monkeypatch.setattr("backend.api.files.common.STREAM_CHUNK_BYTES", 3)

    stream = stream_blob(
        "files/video.mp4",
        tenant_id=None,
        project_id=uuid.uuid4(),
        range_header="bytes=2-8",
    )

    assert (stream.start, stream.end, stream.size, stream.partial) == (2, 8, 10, True)
    assert calls == []  # nothing is read until the response body is iterated
    assert b"".join(stream.chunks) == b"2345678"
    assert calls == [(2, 3), (5, 3), (8, 1)]


def test_open_ended_range_is_not_read_ahead_of_the_consumer(monkeypatch) -> None:
    calls: list[tuple[int, int]] = []
    monkeypatch.setattr("backend.api.files.common.get_object_storage", lambda: _storage(calls))
    monkeypatch.setattr("backend.api.files.common.STREAM_CHUNK_BYTES", 4)

    stream = stream_blob(
        "files/video.mp4",
        tenant_id=None,
        project_id=uuid.uuid4(),
        range_header="bytes=0-",
    )

    # A player that seeks away after the first chunk stops the transfer there.
    assert next(stream.chunks) == b"0123"
    assert calls == [(0, 4)]


def test_whole_object_stream_without_range(monkeypatch) -> None:
    calls: list[tuple[int, int]] = []
    monkeypatch.setattr("backend.api.files.common.get_object_storage", lambda: _storage(calls))

    stream = stream_blob(
        "files/video.mp4",
        tenant_id=None,
        project_id=uuid.uuid4(),
        range_header=None,
    )

    assert stream.partial is False
    assert stream.length == 10
    assert b"".join(stream.chunks) == b"0123456789"
