"""Bounded ZIP members with complete byte counts and integrity hashes."""

from __future__ import annotations

import hashlib
import io
import json
import time
import zipfile
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from typing import IO, Any, BinaryIO

from fastapi.encoders import jsonable_encoder

from backend.modules.library.transfers.blob_stream import CHUNK_BYTES, ObjectReadStream
from backend.modules.object_storage.factory import get_object_storage


class ArchiveWriter:
    def __init__(self, archive: zipfile.ZipFile, checkpoint: Callable[[], None]) -> None:
        self.archive, self.checkpoint = archive, checkpoint
        self.members: list[dict[str, Any]] = []

    def stream(self, path: str, source: BinaryIO, *, compress_type: int | None = None) -> None:
        """Copy ``source`` into one member; ``compress_type`` overrides the archive's."""
        digest, size = hashlib.sha256(), 0
        member: str | zipfile.ZipInfo = path
        if compress_type is not None:
            member = zipfile.ZipInfo(path, date_time=time.localtime()[:6])
            member.compress_type = compress_type
        with self.archive.open(member, "w", force_zip64=True) as target:
            while True:
                self.checkpoint()
                data = source.read(CHUNK_BYTES)
                if not data:
                    break
                target.write(data)
                digest.update(data)
                size += len(data)
        self.members.append({"path": path, "bytes": size, "sha256": digest.hexdigest()})

    @contextmanager
    def sink(self, path: str) -> Iterator[MemberSink]:
        """A sequential writable member for encoders that emit their own bytes."""
        with self.archive.open(path, "w", force_zip64=True) as target:
            sink = MemberSink(target, self.checkpoint)
            yield sink
        self.members.append({"path": path, "bytes": sink.size, "sha256": sink.digest.hexdigest()})

    def blob(
        self,
        path: str,
        key: str,
        *,
        expected_sha256: str | None = None,
        expected_size: int | None = None,
    ) -> None:
        reader = get_object_storage().range_reader(key)
        with io.BufferedReader(ObjectReadStream(reader, self.checkpoint), CHUNK_BYTES) as stream:
            self.stream(path, stream)
        member = self.members[-1]
        if (
            member["bytes"] != reader.size
            or (expected_size is not None and member["bytes"] != expected_size)
            or (expected_sha256 is not None and member["sha256"] != expected_sha256)
        ):
            raise IOError("The archived object is incomplete")

    def json(self, path: str, value: Any) -> None:
        self.rows(path, [value], array=False)

    def rows(self, path: str, rows: Iterable[Any], *, array: bool = True) -> None:
        """Encode rows incrementally; no row count or field-length preview cap."""
        digest, size = hashlib.sha256(), 0
        encoder = json.JSONEncoder(ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        with self.archive.open(path, "w", force_zip64=True) as target:

            def write(value: str) -> None:
                nonlocal size
                data = value.encode("utf-8")
                target.write(data)
                digest.update(data)
                size += len(data)

            if array:
                write("[")
            for index, row in enumerate(rows):
                self.checkpoint()
                if array and index:
                    write(",")
                for part in encoder.iterencode(jsonable_encoder(row)):
                    write(part)
            if array:
                write("]")
        self.members.append({"path": path, "bytes": size, "sha256": digest.hexdigest()})


class MemberSink(io.RawIOBase):
    """Count and hash bytes written to one ZIP member; encoders may ask its position."""

    def __init__(self, target: IO[bytes], checkpoint: Callable[[], None]) -> None:
        super().__init__()
        self.target, self.checkpoint = target, checkpoint
        self.digest, self.size = hashlib.sha256(), 0

    def writable(self) -> bool:
        return True

    def write(self, data: Any) -> int:
        self.checkpoint()
        view = memoryview(data).cast("B")
        self.target.write(view)
        self.digest.update(view)
        self.size += len(view)
        return len(view)

    def tell(self) -> int:
        return self.size
