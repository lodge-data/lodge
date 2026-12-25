"""
File upload endpoint for document ingestion.
"""

import logging
import os
import uuid

from fastapi import APIRouter, Depends, Form, Header, HTTPException, UploadFile, status
from pydantic import Field

import backend.core.clients.redis as _redis_module
from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    parse_actor,
    verify_project_access,
    verify_project_capability,
    verify_project_export_controls,
    verify_project_irb_active,
)
from backend.api.response_docs import OpenResponse
from backend.config import settings
from backend.core.auth.base import AuthUser
from backend.core.clients.redis import STAGING_TTL_SECONDS
from backend.core.ingestion.categories import classify
from backend.core.ingestion.document_persistence import stage_source_document_with_blob
from backend.core.ingestion.filefilter import should_allow_file
from backend.core.ingestion.pipeline_registry import (
    IngestionPipelineUnavailable,
    get_ingestion_pipeline,
    set_ingestion_pipeline,
)
from backend.core.ingestion.tracker import compute_hash, needs_processing
from backend.core.project_branches.runtime import current_project_branch_argument
from backend.models.connectors.ingestion_jobs import IngestionJob

router = APIRouter(tags=["upload"])


class DocumentUploadResult(OpenResponse):
    """Outcome of one upload, whether processed inline or deferred to a worker."""

    filename: str
    status: str = Field(
        description='Processing state, for example "processed", "skipped", "failed", or "pending".'
    )
    asset_kind: str
    document_id: uuid.UUID | None
    file_id: uuid.UUID | None
    chunk_count: int
    error: str | None
    job_id: uuid.UUID | None = Field(
        description="Worker job processing a deferred upload; null when handled inline."
    )


logger = logging.getLogger(__name__)

# Documents at or below this size are partitioned, chunked, and
# embedded synchronously in-request (immediate "indexed" UX for
# typical chat attachments). Anything larger gets a fast-ack: the
# Document row + source blob are persisted (processing_status
# "pending"), the bytes are staged in Redis, and partitioning /
# chunking / embedding run on the dramatiq worker via the existing
# ``process_upload`` actor — the response returns immediately either
# way.
#
# Why 1 MiB: a measured 2.1 MB docx (24.8 MB document.xml, ~6,200
# tables) takes ~17 s just to partition+chunk (12,499 elements /
# 13,570 chunks) and then needs ~1,357 sequential embedding API calls
# at the default ``embedding_batch_size=10`` — many minutes inside
# the request, which times out the frontend and (under a single
# uvicorn worker) blocks every other request. Office formats are
# zip-compressed, so on-disk size understates parse cost by ~10x;
# 1 MiB keeps worst-case inline work in the low seconds.
INLINE_PROCESSING_MAX_BYTES = 1 * 1024 * 1024

ALLOWED_MIME_TYPES = {
    "application/pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/msword",
    "application/vnd.ms-excel",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "application/vnd.ms-excel.sheet.macroenabled.12",
    "text/csv",
    "text/tab-separated-values",
    "text/plain",
    "text/html",
}
ALLOWED_UPLOAD_CATEGORIES = {"documents", "spreadsheets"}


def set_pipeline(pipeline) -> None:
    set_ingestion_pipeline(pipeline)


def _get_pipeline():
    try:
        return get_ingestion_pipeline()
    except IngestionPipelineUnavailable as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Ingestion pipeline not initialized",
        ) from exc


def get_pipeline():
    return _get_pipeline()


@router.post("/documents/upload", response_model=DocumentUploadResult)
async def upload_document(
    file: UploadFile,
    project_id: uuid.UUID = Form(...),
    user: AuthUser = Depends(get_current_user),
    app_workspace_id: str | None = Header(
        default=None, alias="X-Lodge-App-Workspace-Id", include_in_schema=False
    ),
) -> dict:
    """Upload a file and run it through the ingestion pipeline.

    A document an App Workspace app uploads (the host bridge marks it with
    ``X-Lodge-App-Workspace-Id``) is always processed on the worker: an app
    in a loop must not be able to hold API request slots with inline
    partitioning and embedding. The header can only make processing deferred,
    never skip a gate."""
    # Access + IRB gate FIRST — unauthorized callers and lapsed-
    # protocol projects shouldn't learn whether the pipeline is
    # configured, and the file-type / size checks downstream are
    # pointless for a caller who's going to be 403'd anyway.
    with get_session() as session:
        verify_project_access(session, project_id, user, capability="asset.read.content")
        verify_project_capability(session, project_id, user, "asset.write.content")
        # IRB protocol gate. Registered-but-lapsed protocols
        # block new data collection with 403; unregulated projects
        # (no irb_metadata) pass. Runs inside the same session as
        # the access check so a TOCTOU race between the two lookups
        # can't smuggle an upload past a just-expired protocol.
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

    pipeline = _get_pipeline()

    # Cheap checks (before reading file into memory)
    filename = os.path.basename(file.filename or "unnamed")
    mime_type = (file.content_type or "application/octet-stream").lower()

    if (
        mime_type not in ALLOWED_MIME_TYPES
        and classify(mime_type, filename) not in ALLOWED_UPLOAD_CATEGORIES
    ):
        logger.info("Upload rejected for %s: unsupported MIME type %s", filename, mime_type)
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail="File type not supported",
        )
    allowed, reason = should_allow_file(filename)
    if not allowed:
        logger.info("Upload rejected for %s: %s", filename, reason)
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail="File type not supported",
        )

    data = await file.read()
    if not data:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded file is empty",
        )
    if len(data) > settings.max_upload_bytes:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"File too large (max {settings.max_upload_bytes // 1024 // 1024} MB)",
        )

    if classify(mime_type, filename) == "documents" and (
        len(data) > INLINE_PROCESSING_MAX_BYTES or bool(app_workspace_id)
    ):
        return _defer_document_processing(
            pipeline,
            filename=filename,
            data=data,
            mime_type=mime_type,
            project_id=project_id,
            user=user,
        )

    result = await pipeline.process_file(
        filename=filename,
        data=data,
        mime_type=mime_type,
        project_id=project_id,
    )

    return {
        "filename": result.filename,
        "status": result.status,
        "asset_kind": result.asset_kind,
        "document_id": str(result.document_id) if result.document_id else None,
        "file_id": str(result.file_id) if result.file_id else None,
        "chunk_count": result.chunk_count,
        "error": result.error,
        "job_id": None,
    }


def _defer_document_processing(
    pipeline,
    *,
    filename: str,
    data: bytes,
    mime_type: str,
    project_id: uuid.UUID,
    user: AuthUser,
) -> dict:
    """Fast-ack a heavy document upload.

    Persists the Document row ("pending") + source blob so the UI can
    show the document immediately with its normal pending treatment,
    stages the bytes in Redis, and enqueues the existing
    ``process_upload`` worker actor to do partition/chunk/embed off
    the request thread. Mirrors the staging order of ``POST
    /jobs/ingest`` and ``POST /tables/upload``: doc+blob first, then
    job row, then Redis, then enqueue — every failure mode leaves a
    "pending" Document that a same-bytes re-upload heals (the
    tracker reprocesses pending docs).
    """
    from backend.workers.ingest import process_upload

    content_hash = compute_hash(data)

    # Same dedup short-circuit the inline pipeline applies: unchanged
    # content never enqueues a redundant worker job.
    with pipeline.session_factory() as session:
        should_process, existing = needs_processing(session, filename, project_id, content_hash)
    if not should_process:
        logger.info("Deferred upload skipped for %s -- content unchanged", filename)
        return {
            "filename": filename,
            "status": "skipped",
            "asset_kind": "document",
            "document_id": str(existing.id) if existing else None,
            "file_id": None,
            "chunk_count": existing.chunk_count if existing else 0,
            "error": None,
            "job_id": None,
        }

    staged_doc_id, blob_error = stage_source_document_with_blob(
        session_factory=pipeline.session_factory,
        object_storage=pipeline.object_storage,
        filename=filename,
        title=filename,
        mime_type=mime_type,
        project_id=project_id,
        content_hash=content_hash,
        data=data,
    )
    if blob_error:
        return {
            "filename": filename,
            "status": "failed",
            "asset_kind": "document",
            "document_id": str(staged_doc_id) if staged_doc_id else None,
            "file_id": None,
            "chunk_count": 0,
            "error": blob_error,
            "job_id": None,
        }

    with get_session() as session:
        job = IngestionJob(
            project_id=project_id,
            started_by=parse_actor(user),
            job_type="upload",
            total_files=1,
        )
        session.add(job)
        session.commit()
        session.refresh(job)
        job_id = job.id

    staging_key = f"upload:{job_id}"
    # Module-attribute call so the test fixture that monkeypatches
    # ``backend.core.redis_client.get_redis`` reaches us (a
    # ``from … import get_redis`` would bake a stale reference).
    _redis_module.get_redis().setex(staging_key, STAGING_TTL_SECONDS, data)

    process_upload.send(
        job_id=str(job_id),
        staging_key=staging_key,
        filename=filename,
        mime_type=mime_type,
        project_branch_id=current_project_branch_argument(),
    )

    logger.info(
        "Deferred upload for %s (%d bytes > %d inline cap): document %s, job %s",
        filename,
        len(data),
        INLINE_PROCESSING_MAX_BYTES,
        staged_doc_id,
        job_id,
    )
    return {
        "filename": filename,
        "status": "pending",
        "asset_kind": "document",
        "document_id": str(staged_doc_id),
        "file_id": None,
        "chunk_count": 0,
        "error": None,
        "job_id": str(job_id),
    }
