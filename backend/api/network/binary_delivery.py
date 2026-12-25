"""Bounded delivery helpers for packed network graph artifacts.

Artifact construction may need bytes, but a cache hit must not turn a large
object into a second process-sized allocation just to send it to the browser.
This module bridges the synchronous object-storage interface to FastAPI's
streaming response with a two-chunk backpressure queue.
"""

from __future__ import annotations

import queue
import threading
import uuid
import zlib
from dataclasses import dataclass
from typing import Any, Iterator, cast

from fastapi.responses import Response, StreamingResponse

from backend.core.middleware.tenant_context import tenant_scope
from backend.modules.object_storage.base import ObjectStorageBackend

_QUEUE_SIZE = 2
_MAX_CONCURRENT_PRODUCERS = 8
_MAX_CONCURRENT_COMPRESSORS = 2
_END = object()
_PRODUCER_SLOTS = threading.BoundedSemaphore(_MAX_CONCURRENT_PRODUCERS)
_COMPRESSOR_SLOTS = threading.BoundedSemaphore(_MAX_CONCURRENT_COMPRESSORS)


class _StreamCancelled(Exception):
    """Internal signal used to stop a provider read after client disconnect."""


@dataclass(frozen=True)
class StoredArtifactBody:
    """A reference to an already-persisted artifact, rather than its bytes."""

    key: str
    size: int
    tenant_id: uuid.UUID | None = None


def stored_artifact_body(
    artifact: dict,
    *,
    tenant_id: uuid.UUID | None = None,
) -> StoredArtifactBody:
    key = artifact.get("blob_key")
    size = artifact.get("byte_size")
    if not isinstance(key, str) or not key:
        raise RuntimeError("network graph artifact has no storage key")
    if not isinstance(size, int) or size < 0:
        raise RuntimeError("network graph artifact has no valid byte size")
    return StoredArtifactBody(key=key, size=size, tenant_id=tenant_id)


class _QueueWriter:
    def __init__(self, output: queue.Queue[object], stopped: threading.Event) -> None:
        self._output = output
        self._stopped = stopped

    def write(self, data: bytes) -> int:
        if not data:
            return 0
        if self._stopped.is_set():
            raise _StreamCancelled
        while not self._stopped.is_set():
            try:
                self._output.put(data, timeout=0.5)
                return len(data)
            except queue.Full:
                continue
        raise _StreamCancelled


def iter_stored_artifact(
    storage: ObjectStorageBackend,
    body: StoredArtifactBody,
    *,
    gzip_encoded: bool = False,
) -> Iterator[bytes]:
    """Yield one stored object with bounded producer/consumer buffering."""

    _PRODUCER_SLOTS.acquire()
    compressor_slot = gzip_encoded
    if compressor_slot:
        _COMPRESSOR_SLOTS.acquire()
    output: queue.Queue[object] = queue.Queue(maxsize=_QUEUE_SIZE)
    stopped = threading.Event()

    def produce() -> None:
        try:
            destination = _QueueWriter(output, stopped)
            with tenant_scope(body.tenant_id):
                written = storage.download_to(body.key, cast(Any, destination))
            if written != body.size:
                raise RuntimeError(
                    "network graph artifact changed during delivery "
                    f"(expected {body.size} bytes, received {written})"
                )
        except _StreamCancelled:
            return
        except BaseException as exc:  # propagate storage errors to the response
            while not stopped.is_set():
                try:
                    output.put(exc, timeout=0.5)
                    break
                except queue.Full:
                    continue
        finally:
            while not stopped.is_set():
                try:
                    output.put(_END, timeout=0.5)
                    break
                except queue.Full:
                    continue
            _PRODUCER_SLOTS.release()

    producer = threading.Thread(
        target=produce,
        name="network-graph-artifact-stream",
        daemon=True,
    )
    producer.start()
    compressor: Any = zlib.compressobj(level=1, wbits=31) if gzip_encoded else None
    try:
        while True:
            item = output.get()
            if item is _END:
                if compressor is not None:
                    tail = compressor.flush()
                    if tail:
                        yield tail
                return
            if isinstance(item, BaseException):
                raise item
            chunk = cast(bytes, item)
            if compressor is not None:
                chunk = compressor.compress(chunk)
            if chunk:
                yield chunk
    finally:
        stopped.set()
        producer.join(timeout=2.0)
        if compressor_slot:
            _COMPRESSOR_SLOTS.release()


def http_response_for_body(
    body: bytes | StoredArtifactBody,
    *,
    status_code: int,
    media_type: str,
    headers: dict[str, str],
    storage: ObjectStorageBackend | None = None,
) -> Response:
    """Create a normal or bounded streaming FastAPI response."""

    if isinstance(body, bytes):
        return Response(
            content=body,
            status_code=status_code,
            media_type=media_type,
            headers=headers,
        )
    if storage is None:
        raise RuntimeError("streaming artifact response requires object storage")
    return StreamingResponse(
        iter_stored_artifact(
            storage,
            body,
            gzip_encoded=headers.get("Content-Encoding") == "gzip",
        ),
        status_code=status_code,
        media_type=media_type,
        headers=headers,
    )


__all__ = ["StoredArtifactBody", "http_response_for_body", "stored_artifact_body"]
