"""Unit tests for chunked-upload staging primitives.

The reader is what makes a large upload possible at all: it presents an
ordered list of staged parts as one stream without ever holding more
than a part. These tests pin the three properties that matter -- the
bytes come out in order, a part is fetched only when the reader reaches
it, and the reader refuses to be drained in one go.

Releasing the parts is not tested here: it is ``purge_blob_keys`` over
``staged_part_keys``, and that helper owns its own coverage.
"""

from __future__ import annotations

import uuid

import pytest

from backend.core.files.staged_uploads import (
    StagedPartsReader,
    staged_part_key,
    staged_part_keys,
)
from backend.modules.object_storage.base import ObjectNotFoundError


class _FakeStorage:
    """The two storage operations staging uses, and a record of them."""

    def __init__(self, objects: dict[str, bytes]) -> None:
        self.objects = dict(objects)
        self.reads: list[str] = []
        self.deleted: list[str] = []

    def get(self, key: str) -> bytes:
        self.reads.append(key)
        try:
            return self.objects[key]
        except KeyError as exc:
            raise ObjectNotFoundError(key) from exc

    def delete(self, key: str) -> None:
        if key not in self.objects:
            raise ObjectNotFoundError(key)
        del self.objects[key]
        self.deleted.append(key)


class TestStagedPartKeys:
    def test_keys_sort_into_byte_order(self) -> None:
        project_id, session_id = uuid.uuid4(), uuid.uuid4()

        keys = staged_part_keys(project_id=project_id, session_id=session_id, count=11)

        assert keys == sorted(keys)

    def test_a_negative_index_is_rejected(self) -> None:
        with pytest.raises(ValueError):
            staged_part_key(project_id=uuid.uuid4(), session_id=uuid.uuid4(), index=-1)


class TestStagedPartsReader:
    def test_parts_stream_out_in_order(self) -> None:
        storage = _FakeStorage({"a": b"first", "b": b"second", "c": b"third"})
        reader = StagedPartsReader(storage, ["a", "b", "c"])

        joined = b""
        while True:
            block = reader.read(4)
            if not block:
                break
            joined += block

        assert joined == b"firstsecondthird"

    def test_a_part_is_fetched_only_when_the_reader_reaches_it(self) -> None:
        """Peak memory is one part, which is only true if reads are lazy."""
        storage = _FakeStorage({"a": b"first", "b": b"second"})
        reader = StagedPartsReader(storage, ["a", "b"])

        reader.read(3)

        assert storage.reads == ["a"]

    def test_reading_without_a_bound_is_refused(self) -> None:
        """``read(-1)`` routes to ``readall``, which must not drain a file."""
        storage = _FakeStorage({"a": b"first"})
        reader = StagedPartsReader(storage, ["a"])

        with pytest.raises(ValueError):
            reader.read()
        with pytest.raises(ValueError):
            reader.readall()

    def test_an_empty_part_list_reads_as_an_empty_stream(self) -> None:
        reader = StagedPartsReader(_FakeStorage({}), [])

        assert reader.read(16) == b""

    def test_readinto_fills_a_caller_buffer(self) -> None:
        storage = _FakeStorage({"a": b"first", "b": b"second"})
        reader = StagedPartsReader(storage, ["a", "b"])
        target = bytearray(5)

        written = reader.readinto(memoryview(target))

        assert written == 5
        assert bytes(target) == b"first"

    def test_a_scan_can_rewind_to_the_start_and_reread_every_byte(self) -> None:
        """The malware scanner reads the stream, then seeks back to persist it."""
        storage = _FakeStorage({"a": b"first", "b": b"second"})
        reader = StagedPartsReader(storage, ["a", "b"])
        start = reader.tell()

        first_pass = b""
        while block := reader.read(4):
            first_pass += block
        assert reader.tell() == len(first_pass)

        reader.seek(start)
        second_pass = b""
        while block := reader.read(4):
            second_pass += block

        assert first_pass == second_pass == b"firstsecond"
        assert reader.seekable()

    def test_seeking_forward_skips_into_a_later_part(self) -> None:
        storage = _FakeStorage({"a": b"first", "b": b"second"})
        reader = StagedPartsReader(storage, ["a", "b"])

        assert reader.seek(7) == 7
        assert reader.read(10) == b"cond"

    def test_relative_seeks_are_refused(self) -> None:
        reader = StagedPartsReader(_FakeStorage({"a": b"first"}), ["a"])

        with pytest.raises(ValueError):
            reader.seek(1, 1)
