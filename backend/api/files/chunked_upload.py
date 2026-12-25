"""Resumable chunked upload routes for large project files.

Each route states its own capability and policy gates inline rather than
behind a local helper. That repetition is the house form and is enforced:
``api_surface_inventory.json`` records the proof helpers per route and a
contract test fails unless they are called at the route boundary, so a
gate can never be lost behind an indirection.

A single-request upload cannot exceed the reverse proxy's body limit and
is held whole in API memory while it is read, which rules it out for a
multi-gigabyte video. These routes take the same file as a sequence of
ordinary sub-limit requests: the client opens a session, sends chunks in
order, and completes, at which point the staged parts are streamed into
one blob and become a normal File asset. Nothing downstream of that
knows the difference -- promotion, playback and lineage see exactly the
asset the single-request route produces.

The staged parts are the only thing that outlives a request, and they
are reclaimed on completion, on an explicit abort, and by the retention
sweep for sessions nobody came back to finish.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import BinaryIO, cast

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    HTTPException,
    Request,
    status,
)
from starlette.concurrency import run_in_threadpool

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    parse_actor,
    verify_project_export_controls,
    verify_project_irb_active,
)
from backend.config import settings
from backend.core.auth.base import AuthUser
from backend.core.auth.file_creation import verify_file_creation
from backend.core.files import create_verified_stream_file_asset
from backend.core.files.staged_uploads import (
    StagedPartsReader,
    staged_part_key,
    staged_part_keys,
)
from backend.core.security.malware import max_scannable_upload_bytes
from backend.models.file_asset import FileAssetRead
from backend.models.file_upload_sessions import (
    UPLOAD_SESSION_ABORTED,
    UPLOAD_SESSION_COMPLETED,
    UPLOAD_SESSION_OPEN,
    FileUploadSession,
)
from backend.modules.object_storage import (
    ObjectStorageError,
    get_object_storage,
    project_storage_scope,
)
from backend.modules.object_storage.cleanup import purge_blob_keys
from backend.modules.object_storage.quota import FreeStorageLimitReached
from backend.modules.ontology.entity_evidence import DIRECT_UPLOAD_SOURCE

from .common import (
    file_or_404,
    file_read_model,
    project_tenant_id_or_404,
    size_label,
)
from .schemas import UploadSessionCreate, UploadSessionRead
from .upload_chunk_body import CHUNK_OPENAPI, read_chunk
from .upload_session_support import (
    _locked_session_or_404,
    _owned_session_or_404,
    _reject_unusable,
    _session_read,
)

router = APIRouter()
logger = logging.getLogger(__name__)


@router.post(
    "/upload/sessions",
    response_model=UploadSessionRead,
    status_code=status.HTTP_201_CREATED,
)
def create_upload_session(
    project_id: uuid.UUID,
    payload: UploadSessionCreate,
    user: AuthUser = Depends(get_current_user),
) -> UploadSessionRead:
    """Open a resumable upload and return the chunk plan to follow."""
    if user.principal_kind != "user":
        raise HTTPException(403, "Personal file uploads require a user-owned credential")
    if payload.size_bytes <= 0:
        raise HTTPException(status_code=400, detail="Uploaded file is empty")
    # Refuse here, not at completion: a file the scanner cannot accept would
    # otherwise transfer every byte before being turned away.
    max_bytes = max_scannable_upload_bytes(settings.max_chunked_upload_bytes)
    if payload.size_bytes > max_bytes:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"File too large (max {size_label(max_bytes)})",
        )
    with get_session() as session:
        verify_file_creation(session, project_id, user)
        verify_project_irb_active(
            session,
            project_id,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        verify_project_export_controls(
            session,
            project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        actor_id = parse_actor(user)
        tenant_id = project_tenant_id_or_404(session, project_id)
        upload = FileUploadSession(
            project_id=project_id,
            tenant_id=tenant_id,
            filename=payload.filename,
            content_type=payload.content_type or "application/octet-stream",
            size_bytes=payload.size_bytes,
            chunk_bytes=settings.upload_chunk_bytes,
            expires_at=datetime.now(timezone.utc)
            + timedelta(hours=settings.upload_session_ttl_hours),
            created_by=actor_id,
        )
        session.add(upload)
        session.commit()
        session.refresh(upload)
        return _session_read(upload)


@router.get("/upload/sessions/{session_id}", response_model=UploadSessionRead)
def get_upload_session(
    project_id: uuid.UUID,
    session_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> UploadSessionRead:
    """Report how far an upload got, so a client can resume exactly."""
    with get_session() as session:
        verify_file_creation(session, project_id, user)
        upload = _owned_session_or_404(session, project_id, session_id, parse_actor(user))
        return _session_read(upload)


@router.put(
    "/upload/sessions/{session_id}/chunks/{chunk_index}",
    response_model=UploadSessionRead,
    openapi_extra=CHUNK_OPENAPI,
)
async def upload_session_chunk(
    project_id: uuid.UUID,
    session_id: uuid.UUID,
    chunk_index: int,
    request: Request,
    user: AuthUser = Depends(get_current_user),
) -> UploadSessionRead:
    """Store one part of an open upload.

    Chunks are strictly sequential, so the staged parts can never contain
    a hole that completion would silently join across. Re-sending a chunk
    the server already has is a no-op rather than an error: an ambiguous
    network failure leaves the client unable to tell whether its last
    request landed, and the safe reaction to that is to send it again.
    """
    if chunk_index < 0:
        raise HTTPException(400, "Chunk index must be non-negative")
    chunk, chunk_size, observed_hash, declared_hash = await read_chunk(
        request, settings.upload_chunk_bytes
    )
    with get_session() as session:
        verify_file_creation(session, project_id, user)
        verify_project_irb_active(
            session,
            project_id,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        verify_project_export_controls(
            session,
            project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        upload = _locked_session_or_404(session, project_id, session_id, parse_actor(user))
        if upload.status in {"finalizing", "checking", "stalled"}:
            raise HTTPException(409, "Upload is being checked and saved")
        if upload.status == UPLOAD_SESSION_COMPLETED:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT, detail="Upload already completed"
            )
        _reject_unusable(upload)
        if chunk_index < upload.received_chunks:
            from hashlib import sha256

            with project_storage_scope(upload.tenant_id, project_id):
                prior = get_object_storage().get(
                    staged_part_key(project_id=project_id, session_id=session_id, index=chunk_index)
                )
            if declared_hash != observed_hash or observed_hash != sha256(prior).hexdigest():
                raise HTTPException(409, "Stored chunk does not match the selected file")
            return _session_read(upload)
        if chunk_index > upload.received_chunks:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Expected chunk {upload.received_chunks}",
            )
        if not chunk_size:
            raise HTTPException(status_code=400, detail="Chunk is empty")
        if chunk_size > upload.chunk_bytes:
            raise HTTPException(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail=f"Chunk exceeds {upload.chunk_bytes} bytes",
            )
        if upload.received_bytes + chunk_size > upload.size_bytes:
            raise HTTPException(status_code=400, detail="Chunks exceed the declared file size")
        expected_bytes = min(upload.chunk_bytes, upload.size_bytes - upload.received_bytes)
        if chunk_size != expected_bytes:
            raise HTTPException(400, f"Expected exactly {expected_bytes} bytes for this chunk")
        if observed_hash != declared_hash:
            raise HTTPException(status_code=400, detail="Chunk failed its SHA-256 check")
        key = staged_part_key(project_id=project_id, session_id=session_id, index=chunk_index)
        try:
            with project_storage_scope(upload.tenant_id, project_id):
                await run_in_threadpool(
                    get_object_storage().put, key, chunk, content_type="application/octet-stream"
                )
        except FreeStorageLimitReached:
            raise
        except ObjectStorageError as exc:
            raise HTTPException(status_code=503, detail="File storage unavailable") from exc
        filename = upload.filename
        content_type = upload.content_type
        declared_size = upload.size_bytes
        chunk_bytes = upload.chunk_bytes
        received_bytes = upload.received_bytes + chunk_size
        upload.received_bytes = received_bytes
        upload.received_chunks = chunk_index + 1
        session.add(upload)
        session.commit()
        # Built from what was just written rather than re-read: a commit
        # expires the instance, and reading it back would be a third
        # round trip to the row for values already in hand.
        return UploadSessionRead(
            id=session_id,
            status=UPLOAD_SESSION_OPEN,
            filename=filename,
            content_type=content_type,
            size_bytes=declared_size,
            chunk_bytes=chunk_bytes,
            received_bytes=received_bytes,
            next_chunk_index=chunk_index + 1,
            file_id=None,
        )


@router.post("/upload/sessions/{session_id}/complete", response_model=FileAssetRead)
def complete_upload_session(
    project_id: uuid.UUID,
    session_id: uuid.UUID,
    background: BackgroundTasks,
    user: AuthUser = Depends(get_current_user),
) -> FileAssetRead:
    """Join the staged parts into the File asset the upload was for.

    Completing twice returns the same file rather than building a second
    one: the session records which asset it produced, and a client that
    lost the first response has no other way to find out that it won.

    Deliberately a sync route, so it runs in the threadpool. Completion
    reads every staged part twice (malware scan, then the joined write)
    and waits on the scanner's verdict: minutes for a full-length video.
    As a coroutine, that blocking work would stall every other request on
    the API process's event loop for the whole time.
    """
    with get_session() as session:
        verify_file_creation(session, project_id, user)
        verify_project_irb_active(
            session,
            project_id,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        verify_project_export_controls(
            session,
            project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        actor_id = parse_actor(user)
        upload = _locked_session_or_404(session, project_id, session_id, actor_id)
        if upload.status == UPLOAD_SESSION_COMPLETED and upload.file_id is not None:
            return file_read_model(file_or_404(session, project_id, upload.file_id))
        _reject_unusable(upload)
        if upload.status in {"finalizing", "checking", "stalled"}:
            raise HTTPException(409, "Upload is being checked and saved")
        if upload.size_bytes > 2047 * 1024 * 1024:
            raise HTTPException(400, "Large files must use worker-backed upload finalization")
        if upload.received_bytes != upload.size_bytes:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"Upload is incomplete: {upload.received_bytes} of "
                    f"{upload.size_bytes} bytes received"
                ),
            )
        storage = get_object_storage()
        keys = staged_part_keys(
            project_id=project_id, session_id=session_id, count=upload.received_chunks
        )
        try:
            file_asset = create_verified_stream_file_asset(
                session,
                project_id=project_id,
                tenant_id=upload.tenant_id,
                created_by=actor_id,
                source=cast(BinaryIO, StagedPartsReader(storage, keys)),
                size_bytes=upload.size_bytes,
                # No caller could have declared this: the digest over the
                # joined parts only exists once they stream past.
                content_hash=None,
                filename=upload.filename,
                content_type=upload.content_type,
                metadata={"source": DIRECT_UPLOAD_SOURCE},
                object_storage=storage,
            )
        except FreeStorageLimitReached:
            raise
        except ObjectStorageError as exc:
            raise HTTPException(status_code=503, detail="File storage unavailable") from exc
        upload.status = UPLOAD_SESSION_COMPLETED
        upload.file_id = file_asset.id
        session.add(upload)
        session.commit()
        session.refresh(file_asset)
        # The parts are dead the moment the joined blob is durable, but
        # releasing them is one blocking delete per part -- seconds of
        # storage round trips on a large file. The operator is waiting on
        # this response and the sweep owns anything missed, so it happens
        # after the response rather than inside it.
        background.add_task(
            _release_staged_parts,
            tenant_id=upload.tenant_id,
            project_id=upload.project_id,
            session_id=upload.id,
            chunk_count=upload.received_chunks,
        )
        return file_read_model(file_asset)


@router.delete("/upload/sessions/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
def abort_upload_session(
    project_id: uuid.UUID,
    session_id: uuid.UUID,
    background: BackgroundTasks,
    user: AuthUser = Depends(get_current_user),
) -> None:
    """Cancel an upload and release whatever it had staged."""
    with get_session() as session:
        verify_file_creation(session, project_id, user)
        upload = _locked_session_or_404(session, project_id, session_id, parse_actor(user))
        if upload.status == UPLOAD_SESSION_COMPLETED:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Upload already completed",
            )
        released = upload.status != UPLOAD_SESSION_ABORTED
        pending_scan = (upload.finalization_context or {}).get("pending_scan")
        tenant_id = upload.tenant_id
        chunk_count = upload.received_chunks
        if upload.lease_token is not None:
            from backend.core.runtime import cancel_run
            from backend.modules.files.upload_run_kind import UPLOAD_RUN_KIND

            cancel_run(
                session,
                UPLOAD_RUN_KIND,
                upload.id,
                lease_token=upload.lease_token,
                status=UPLOAD_SESSION_ABORTED,
                values={
                    "phase": "Upload cancelled",
                    "cancel_requested_at": datetime.now(timezone.utc),
                },
            )
        else:
            upload.status = UPLOAD_SESSION_ABORTED
            upload.phase = "Upload cancelled"
            upload.cancel_requested_at = datetime.now(timezone.utc)
            session.add(upload)
        session.commit()
        if released:
            background.add_task(
                _release_staged_parts,
                tenant_id=tenant_id,
                project_id=project_id,
                session_id=session_id,
                chunk_count=chunk_count,
                pending_scan=pending_scan,
            )


def _release_staged_parts(
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    session_id: uuid.UUID,
    chunk_count: int,
    pending_scan: dict | None = None,
) -> None:
    """Drop a session's staged parts after the response has gone out.

    Takes plain values rather than the session row: it runs once the
    request's database session is closed, and a detached instance would
    raise on the first attribute it read.

    ``purge_blob_keys`` is already the fail-open policy for this -- it
    logs each key it could not remove and carries on -- so anything
    missed is reclaimed by the retention sweep rather than surfacing on
    an upload that already produced a durable file.
    """
    with project_storage_scope(tenant_id, project_id):
        purge_blob_keys(
            staged_part_keys(project_id=project_id, session_id=session_id, count=chunk_count)
        )
    if pending_scan:
        from backend.core.security.azure_malware import PendingScan, delete_scan

        try:
            delete_scan(PendingScan(**pending_scan))
        except Exception:
            logger.warning(
                "Upload %s quarantine cleanup will retry during retention",
                session_id,
                exc_info=True,
            )
