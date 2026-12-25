"""Shared helpers for project file asset routes."""

from __future__ import annotations

import re
import uuid
from collections.abc import Iterator
from dataclasses import dataclass

from fastapi import HTTPException, status
from fastapi.responses import StreamingResponse

from backend.core.ontology.branch_scope import visible_scoped_row_or_none
from backend.models.file_asset import FileAsset, FileAssetRead
from backend.models.projects.projects import Project
from backend.modules.metering.admission import AdmissionRefused
from backend.modules.object_storage import (
    ObjectNotFoundError,
    ObjectStorageError,
    get_object_storage,
    project_storage_scope,
)


def read_blob(
    blob_key: str,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
) -> bytes:
    with project_storage_scope(tenant_id, project_id):
        try:
            return get_object_storage().get(blob_key)
        except ObjectNotFoundError as exc:
            raise HTTPException(status_code=404, detail="File blob not found") from exc
        except ObjectStorageError as exc:
            raise HTTPException(status_code=503, detail="File storage unavailable") from exc


# Offsets are bounded to 19 digits (any object size fits): an unbounded digit
# run reaches int()'s conversion limit and would fail as a server error.
_SINGLE_BYTE_RANGE = re.compile(r"^bytes=(\d{0,19})-(\d{0,19})$")


def parse_byte_range(value: str, content_length: int) -> tuple[int, int]:
    """Parse one RFC 9110 byte range; multipart ranges are intentionally rejected."""

    match = _SINGLE_BYTE_RANGE.fullmatch(value.strip())
    if match is None or content_length <= 0:
        raise range_not_satisfiable(content_length)
    start_text, end_text = match.groups()
    if not start_text and not end_text:
        raise range_not_satisfiable(content_length)
    if not start_text:
        suffix_length = int(end_text)
        if suffix_length <= 0:
            raise range_not_satisfiable(content_length)
        start = max(content_length - suffix_length, 0)
        return start, content_length - 1
    start = int(start_text)
    end = int(end_text) if end_text else content_length - 1
    if start >= content_length or end < start:
        raise range_not_satisfiable(content_length)
    return start, min(end, content_length - 1)


def range_not_satisfiable(content_length: int) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_416_RANGE_NOT_SATISFIABLE,
        detail="Requested byte range is not satisfiable",
        headers={"Content-Range": f"bytes */{content_length}"},
    )


# One storage read per chunk: large enough that a video segment is a handful
# of reads, small enough that a viewer who seeks away stops the transfer
# within a megabyte rather than after the rest of the file.
STREAM_CHUNK_BYTES = 1024 * 1024


@dataclass(frozen=True)
class BlobByteStream:
    """The bytes a response will carry, read lazily one chunk at a time."""

    start: int
    end: int
    size: int
    partial: bool
    chunks: Iterator[bytes]

    @property
    def length(self) -> int:
        return self.end - self.start + 1


def stream_blob(
    blob_key: str,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    range_header: str | None,
) -> BlobByteStream:
    """Stream a whole object or one byte range without holding it in memory.

    A browser's media element opens every file with ``bytes=0-`` and then
    seeks with further ranges, so the open-ended request must not buffer the
    remainder of a multi-gigabyte object. The size and range are resolved
    up front, so an unsatisfiable range or a missing object still fails
    before any response header is sent.
    """

    with project_storage_scope(tenant_id, project_id):
        try:
            reader = get_object_storage().range_reader(blob_key)
            size = reader.size
            if range_header is None:
                start, end, partial = 0, size - 1, False
            else:
                start, end = parse_byte_range(range_header, size)
                partial = True
        except ObjectNotFoundError as exc:
            raise HTTPException(status_code=404, detail="File blob not found") from exc
        except ObjectStorageError as exc:
            raise HTTPException(status_code=503, detail="File storage unavailable") from exc
        except AdmissionRefused as exc:
            raise HTTPException(
                status_code=429, detail="Storage operation allowance exhausted"
            ) from exc

    def chunks() -> Iterator[bytes]:
        offset = start
        while offset <= end:
            length = min(STREAM_CHUNK_BYTES, end - offset + 1)
            # The scope is re-entered per chunk: the response body is iterated
            # on a worker thread after this function has returned.
            with project_storage_scope(tenant_id, project_id):
                chunk = reader.read(offset, length)
            offset += length
            yield chunk

    return BlobByteStream(start=start, end=end, size=size, partial=partial, chunks=chunks())


def blob_stream_response(
    stream: BlobByteStream,
    *,
    media_type: str,
    headers: dict[str, str],
) -> StreamingResponse:
    """The HTTP response for a :class:`BlobByteStream`, 200 or 206."""

    response_headers = {
        **headers,
        "Accept-Ranges": "bytes",
        "Content-Length": str(stream.length),
    }
    if stream.partial:
        response_headers["Content-Range"] = f"bytes {stream.start}-{stream.end}/{stream.size}"
    return StreamingResponse(
        stream.chunks,
        status_code=status.HTTP_206_PARTIAL_CONTENT if stream.partial else status.HTTP_200_OK,
        media_type=media_type,
        headers=response_headers,
    )


def file_or_404(session, project_id: uuid.UUID, file_id: uuid.UUID) -> FileAsset:
    file_asset = visible_scoped_row_or_none(session, FileAsset, file_id)
    if (
        file_asset is None
        or file_asset.project_id != project_id
        or file_asset.deleted_at is not None
    ):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="File not found")
    project = session.get(Project, project_id)
    if project is None or file_asset.tenant_id != project.tenant_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="File not found")
    return file_asset


def project_tenant_id_or_404(session, project_id: uuid.UUID) -> uuid.UUID:
    project = session.get(Project, project_id)
    if project is None or project.tenant_id is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
    return project.tenant_id


def file_read_model(file_asset: FileAsset) -> FileAssetRead:
    """The API shape of a stored file, including whether bytes exist.

    ``has_blob`` is not a column: a registered file carries metadata with
    no bytes behind it yet, and every route that returns a file has to
    say which it is.
    """
    read = FileAssetRead.model_validate(file_asset)
    read.has_blob = bool(file_asset.blob_key)
    return read


def size_label(byte_count: int) -> str:
    """Render a byte count at the scale an operator reads it in.

    A limit phrased in fixed megabytes degrades badly at the edges: a
    two-gigabyte ceiling reads as "2048 MB", and anything under a
    megabyte reads as "0 MB", which tells the operator their file is too
    large compared to nothing.
    """
    for unit, size in (("GB", 1024**3), ("MB", 1024**2), ("KB", 1024)):
        if byte_count >= size:
            return f"{byte_count / size:.1f}".removesuffix(".0") + f" {unit}"
    return f"{byte_count} bytes"
