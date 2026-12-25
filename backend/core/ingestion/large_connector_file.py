"""Verify and stage large connector files before opening a database transaction."""

from __future__ import annotations

import io
import re
import uuid
from contextvars import copy_context
from dataclasses import dataclass
from hashlib import sha256
from typing import BinaryIO, Callable

from backend.core.connectors.runtime.stream_reader_errors import SyncCancelledError
from backend.core.files.persistence import file_blob_key
from backend.core.security.azure_malware import ScanCancelled
from backend.core.security.malware import scan_stream
from backend.modules.object_storage import project_storage_scope
from backend.modules.object_storage.cleanup import delete_written_keys
from backend.modules.object_storage.streaming import SizedStream, verify_upload

_SEAL = object()


@dataclass(frozen=True)
class StagedConnectorFile:
    key: str
    size: int
    digest: str
    project_id: uuid.UUID
    tenant_id: uuid.UUID | None
    _seal: object

    def require_verified(self, project_id: uuid.UUID, tenant_id: uuid.UUID | None) -> None:
        if (
            self._seal is not _SEAL
            or self.project_id != project_id
            or self.tenant_id != tenant_id
            or not self.key.startswith(f"files/{project_id}/")
            or self.size <= 0
            or re.fullmatch(r"[0-9a-f]{64}", self.digest) is None
        ):
            raise ValueError("A verified connector file is required")


class _ObservedReader(io.RawIOBase):
    def __init__(self, source: BinaryIO, checkpoint: Callable[[int], None]):
        self.source, self.checkpoint = source, checkpoint
        self.digest = sha256()
        self.count = 0
        self.context = copy_context()

    def readable(self) -> bool:
        return True

    def read(self, size: int = -1) -> bytes:
        return self.context.copy().run(self._read, size)

    def _read(self, size: int) -> bytes:
        self.checkpoint(self.count)
        data = self.source.read(size)
        self.digest.update(data)
        self.count += len(data)
        self.checkpoint(self.count)
        return data


def stage_connector_file(
    source: BinaryIO,
    *,
    size: int,
    digest: str,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    content_type: str,
    storage,
    checkpoint: Callable[[str, int], None],
    cancelled: Callable[[], bool] | None,
    destination_key: str | None = None,
    on_scan_pending: Callable[[dict], None] | None = None,
    on_scan_allocated: Callable[[str], None] | None = None,
) -> StagedConnectorFile:
    """Scan and save exactly the downloaded bytes to a fresh immutable key."""
    source.seek(0)

    def scan_progress(phase: str, count: int, proof: dict) -> None:
        if phase == "waiting_for_scan" and proof and on_scan_pending is not None:
            on_scan_pending(proof)
        checkpoint(phase, count)

    try:
        with project_storage_scope(tenant_id, project_id):
            scanned = scan_stream(
                source,
                size,
                progress=scan_progress,
                cancelled=cancelled,
                on_scan_allocated=on_scan_allocated,
            )
    except ScanCancelled as exc:
        raise SyncCancelledError() from exc
    if scanned is not None and scanned != digest:
        raise ValueError("The scanner received different bytes from the downloaded file")
    source.seek(0)
    key = destination_key or file_blob_key(project_id=project_id, file_id=uuid.uuid4())
    observed = _ObservedReader(source, lambda count: checkpoint("saving", count))
    stream = SizedStream(observed, size)
    try:
        with project_storage_scope(tenant_id, project_id):
            result = storage.put(key, stream, content_type=content_type)
            stream.verify_complete()
            verify_upload(storage, key, result, size)
            if observed.digest.hexdigest() != digest:
                raise ValueError("Stored file differs from the checked source")
    except BaseException:
        with project_storage_scope(tenant_id, project_id):
            delete_written_keys(storage, [key])
        raise
    return StagedConnectorFile(key, size, digest, project_id, tenant_id, _SEAL)
