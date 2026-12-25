"""Persistence helpers for generic file assets."""

from __future__ import annotations

import io
import re
import uuid
from hashlib import sha256
from pathlib import Path
from typing import TYPE_CHECKING, Any, BinaryIO, cast

from sqlmodel import Session

from backend.core.ontology.branch_visibility import is_main_owned
from backend.models.file_asset import FileAsset
from backend.modules.object_storage import get_object_storage, project_storage_scope
from backend.modules.object_storage.base import ObjectStorageBackend
from backend.modules.object_storage.cleanup import delete_written_keys
from backend.modules.object_storage.streaming import SizedStream

if TYPE_CHECKING:
    from backend.core.security.azure_malware import CleanScan
    from backend.models.project_branches import ProjectBranch


def _branch_for_file_write(
    session: Session,
    project_id: uuid.UUID,
) -> ProjectBranch | None:
    from backend.modules.project_branches.branches import current_branch

    return current_branch(session, project_id=project_id)


def _record_branch_file(
    session: Session,
    file_asset: FileAsset,
    *,
    created_by: uuid.UUID | None,
) -> None:
    if is_main_owned(file_asset):
        return
    if file_asset.project_id is None:
        raise ValueError("branch-owned file assets require a project")
    from backend.modules.project_branches.branches import record_branch_change

    record_branch_change(
        session,
        project_id=file_asset.project_id,
        tenant_id=file_asset.tenant_id,
        resource_kind="file",
        resource_id=file_asset.id,
        display_name=file_asset.name,
        change_type="created",
        details={
            "filename": file_asset.filename,
            "content_type": file_asset.content_type,
            "size_bytes": file_asset.size_bytes,
            "content_hash": file_asset.content_hash,
        },
        actor_id=created_by,
    )


def file_blob_key(*, project_id: uuid.UUID, file_id: uuid.UUID) -> str:
    return f"files/{project_id}/{file_id}.bin"


def file_revision_blob_key(*, project_id: uuid.UUID, file_id: uuid.UUID, version: int) -> str:
    """Blob key for revision ``version`` of an in-place-revised file asset.

    Revisions never overwrite the previous blob: each one gets its own key
    so historical AssetVersion snapshots keep pointing at readable bytes.
    """
    return f"files/{project_id}/{file_id}.v{version}.bin"


def create_file_asset(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    created_by: uuid.UUID | None,
    data: bytes,
    filename: str,
    content_type: str,
    name: str | None = None,
    preview_text: str | None = None,
    metadata: dict[str, Any] | None = None,
    object_storage: ObjectStorageBackend | None = None,
) -> FileAsset:
    from backend.core.security.malware import scan_bytes

    scan_bytes(data)
    safe_filename = Path(filename).name.strip()[:512] or "artifact.bin"
    display_name = (name or safe_filename.rsplit(".", 1)[0] or safe_filename)[:1024]
    branch = _branch_for_file_write(session, project_id)
    scoped_metadata = dict(metadata or {})
    if branch is not None:
        scoped_metadata["project_branch_id"] = str(branch.id)
    file_asset = FileAsset(
        tenant_id=tenant_id,
        project_id=project_id,
        name=display_name,
        filename=safe_filename,
        content_type=content_type,
        size_bytes=len(data),
        blob_key="pending",
        content_hash=sha256(data).hexdigest(),
        preview_text=(preview_text or None),
        extra_metadata=scoped_metadata,
        project_branch_id=branch.id if branch is not None else None,
        created_by=created_by,
    )
    session.add(file_asset)
    session.flush()
    key = file_blob_key(project_id=project_id, file_id=file_asset.id)
    storage = object_storage or get_object_storage()
    # A system administrator legitimately has no ambient tenant context. The
    # project-derived tenant carried by the FileAsset is still authoritative
    # for its blob, so bind that scope for the storage operation itself.
    with project_storage_scope(tenant_id, project_id):
        storage.put(key, data, content_type=content_type)
    file_asset.blob_key = key
    session.add(file_asset)
    session.flush()
    _record_branch_file(session, file_asset, created_by=created_by)
    return file_asset


def create_registered_file_asset(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    created_by: uuid.UUID | None,
    filename: str,
    content_type: str,
    size_bytes: int,
    name: str | None = None,
    content_hash: str | None = None,
    preview_text: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> FileAsset:
    safe_filename = Path(filename).name.strip()[:512] or "registered-file"
    display_name = (name or safe_filename.rsplit(".", 1)[0] or safe_filename)[:1024]
    branch = _branch_for_file_write(session, project_id)
    scoped_metadata = dict(metadata or {})
    if branch is not None:
        scoped_metadata["project_branch_id"] = str(branch.id)
    file_asset = FileAsset(
        tenant_id=tenant_id,
        project_id=project_id,
        name=display_name,
        filename=safe_filename,
        content_type=content_type or "application/octet-stream",
        size_bytes=max(0, int(size_bytes or 0)),
        blob_key="",
        content_hash=content_hash,
        preview_text=(preview_text or None),
        extra_metadata=scoped_metadata,
        project_branch_id=branch.id if branch is not None else None,
        created_by=created_by,
    )
    session.add(file_asset)
    session.flush()
    _record_branch_file(session, file_asset, created_by=created_by)
    return file_asset


def create_verified_stream_file_asset(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    created_by: uuid.UUID | None,
    source: BinaryIO,
    size_bytes: int,
    content_hash: str | None,
    filename: str,
    content_type: str,
    name: str | None = None,
    metadata: dict[str, Any] | None = None,
    object_storage: ObjectStorageBackend | None = None,
    clean_scan: CleanScan | None = None,
    release_transaction_during_stream: bool = False,
) -> FileAsset:
    """Persist a staged stream, re-verifying its bytes on the way past.

    The bytes are always hashed here, so the digest recorded for the
    asset describes what was actually written rather than what a caller
    claimed to be sending, and the declared ``size_bytes`` is always
    checked. A mismatch deletes the written blob and the row instead of
    registering a truncated file.

    ``content_hash`` is the digest the caller already knows, or ``None``
    when no caller could know it yet -- a chunked upload verifies each
    part as it arrives, but ``sha256`` has no serializable intermediate
    state, so the digest over the joined bytes exists only once they
    stream past here. It has no default: passing ``None`` is a decision
    to record the observed digest rather than check one, and that should
    be visible at the call site.

    A worker whose session contains only authorization reads may release its
    transaction during a long scan and storage write. It must recheck authority
    in the new transaction before committing the returned asset.
    """

    if size_bytes <= 0:
        raise ValueError("verified file streams require a positive declared size")
    if content_hash is not None and re.fullmatch(r"[0-9a-f]{64}", content_hash) is None:
        raise ValueError("verified file streams require a SHA-256 digest")
    if release_transaction_during_stream:
        if session.new or session.dirty or session.deleted:
            raise ValueError("streaming requires a session with no pending changes")
        session.rollback()
    from backend.core.security.malware import scan_stream

    scanned_hash: str | None
    if clean_scan is not None:
        from backend.core.security.azure_malware import CleanScan

        if not isinstance(clean_scan, CleanScan):
            raise ValueError("A verified scanner receipt is required")
        clean_scan.require_valid(size_bytes)
        scanned_hash = clean_scan.pending.sha256
    else:
        with project_storage_scope(tenant_id, project_id):
            scanned_hash = scan_stream(source, size_bytes)
    if scanned_hash is not None and content_hash is not None and scanned_hash != content_hash:
        raise ValueError("file scan does not match the verified source hash")
    safe_filename = Path(filename).name.strip()[:512] or "artifact.bin"
    display_name = (name or safe_filename.rsplit(".", 1)[0] or safe_filename)[:1024]
    branch = _branch_for_file_write(session, project_id)
    scoped_metadata = dict(metadata or {})
    if branch is not None:
        scoped_metadata["project_branch_id"] = str(branch.id)
    file_asset = FileAsset(
        id=uuid.uuid4(),
        tenant_id=tenant_id,
        project_id=project_id,
        name=display_name,
        filename=safe_filename,
        content_type=content_type,
        size_bytes=size_bytes,
        blob_key="pending",
        content_hash=content_hash,
        extra_metadata=scoped_metadata,
        project_branch_id=branch.id if branch is not None else None,
        created_by=created_by,
    )
    if release_transaction_during_stream:
        # Reading the branch opened a transaction. Do not hold its connection
        # while a large object is streamed to Blob storage.
        session.rollback()
    else:
        session.add(file_asset)
        session.flush()
    key = file_blob_key(project_id=project_id, file_id=file_asset.id)
    storage = object_storage or get_object_storage()
    verified = _HashingReader(source)
    with project_storage_scope(tenant_id, project_id):
        try:
            storage.put(
                key, cast(BinaryIO, SizedStream(verified, size_bytes)), content_type=content_type
            )
            observed_hash = verified.digest.hexdigest()
            if verified.bytes_read != size_bytes or (
                content_hash is not None and observed_hash != content_hash
            ):
                raise ValueError("verified file stream changed while being persisted")
            file_asset.blob_key = key
            file_asset.content_hash = observed_hash
            session.add(file_asset)
            session.flush()
            _record_branch_file(session, file_asset, created_by=created_by)
        except BaseException:
            delete_written_keys(storage, [key])
            if session.is_active and not release_transaction_during_stream:
                session.delete(file_asset)
                session.flush()
            raise
    return file_asset


class _HashingReader(io.RawIOBase):
    def __init__(self, source: BinaryIO):
        self.source = source
        self.bytes_read = 0
        self.digest = sha256()

    def read(self, size: int = -1) -> bytes:
        data = self.source.read(size)
        self.bytes_read += len(data)
        self.digest.update(data)
        return data

    def readable(self) -> bool:
        return True


__all__ = [
    "create_file_asset",
    "create_registered_file_asset",
    "create_verified_stream_file_asset",
    "file_blob_key",
    "file_revision_blob_key",
]
