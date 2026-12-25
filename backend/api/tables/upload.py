"""Upload route for data tables."""

from __future__ import annotations

import logging
import os
import uuid

from fastapi import APIRouter, Depends, Form, HTTPException, UploadFile, status

import backend.core.clients.redis as _redis_module
from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    parse_actor,
    verify_asset_capability,
    verify_project_access,
    verify_project_capability,
    verify_project_export_controls,
    verify_project_irb_active,
)
from backend.api.tables.schemas import (
    ALLOWED_EXTENSIONS,
    TableUploadJobResponse,
)
from backend.config import settings
from backend.core.auth.base import AuthUser
from backend.core.clients.redis import STAGING_TTL_SECONDS
from backend.core.project_branches.runtime import current_project_branch_argument
from backend.core.tables.ingestion.branching import visible_table_or_none
from backend.models.connectors.ingestion_jobs import IngestionJob
from backend.modules.assets import AssetKind
from backend.modules.library.destinations import (
    DestinationUnavailable,
    capture_request_destination,
)

router = APIRouter()
logger = logging.getLogger(__name__)


@router.post(
    "/upload",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=TableUploadJobResponse,
)
async def upload_table(
    file: UploadFile,
    project_id: uuid.UUID = Form(...),
    display_name: str = Form(default=""),
    append_to_table_id: uuid.UUID | None = Form(default=None),
    replace_table_id: uuid.UUID | None = Form(default=None),
    user: AuthUser = Depends(get_current_user),
) -> TableUploadJobResponse:
    """Stage a CSV/Excel upload and enqueue async ingestion.

    Returns 202 with a job id; clients poll ``GET /jobs/{job_id}`` for
    status and read the materialized DataTable id from
    ``result_details.datatable_id`` when the job completes.

    Same-content idempotency: if the project already has a live
    DataTable with the same SHA-256 of the parsed source bytes, the
    response sets ``deduped=true`` + ``existing_table_id`` and skips
    the worker. Connector-driven re-syncs go through a different
    code path (the per-source dedup on
    ``(project_id, connector_config_id, source_path)``).

    ``append_to_table_id``: chunked-upload path for extracts larger
    than the per-file bound. The chunk's rows are appended to the
    existing DataTable (schema-compat enforced by the worker) instead
    of creating a new table. The project-level content-hash dedup is
    skipped — appends dedupe per-table on the chunk hash inside
    ``commit_append``, so re-sending an identical chunk is a no-op
    rather than a duplicate append.

    ``replace_table_id``: replaces every row of an existing uploaded
    DataTable with this file's rows as a new transaction, keeping the
    table's id, name, and history. The file must carry exactly the
    table's columns (the same check appends use). Only tables the server
    stamped as plain uploads qualify; any other producer's table is refused
    with 409. A table bound to a spreadsheet qualifies: that spreadsheet's
    next materialize is refused with 409 until it is synced from the new
    version, so it cannot overwrite the replaced rows. The caller needs
    ``asset.write.content`` on the table through its audience. The
    project-level content-hash dedup is skipped."""
    from backend.core.tables.ingestion.core import (
        compute_content_hash,
        find_datatable_by_content_hash,
    )
    from backend.core.tables.ingestion.replace import (
        ReplaceTargetError,
        ReplaceTargetNotFound,
        replace_target,
    )
    from backend.workers.ingest import process_datatable_upload

    if append_to_table_id is not None and replace_table_id is not None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="append_to_table_id and replace_table_id cannot be combined",
        )

    filename = os.path.basename(file.filename or "data.csv")
    ext = os.path.splitext(filename)[1].lower()

    if ext not in ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail=f"Unsupported file type. Allowed: {', '.join(ALLOWED_EXTENSIONS)}",
        )

    with get_session() as session:
        verify_project_access(session, project_id, user, capability="asset.read.content")
        verify_project_capability(session, project_id, user, "asset.write.content")
        try:
            destination = capture_request_destination(session, project_id, user)
        except DestinationUnavailable as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        # IRB protocol gate. A lapsed IRB blocks new
        # datatable ingestion with 403; unregulated projects pass.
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

    data = await file.read()
    if not data:
        raise HTTPException(status_code=400, detail="File is empty")
    if len(data) > settings.max_upload_bytes:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"File too large (max {settings.max_upload_bytes // 1024 // 1024} MB)",
        )

    name = display_name or os.path.splitext(filename)[0]
    content_hash = compute_content_hash(data)

    with get_session() as session:
        if append_to_table_id is not None:
            # Validate the append target up front so a bad table id
            # fails the request, not the async job. This is an
            # optimisation — the worker-side
            # ``append_table_from_dataframe`` re-checks project scope
            # and archival as the authority. Schema compatibility stays
            # a worker concern (it needs the parsed DataFrame). The
            # project-level content-hash dedup below is skipped for
            # appends: a chunk's bytes may legitimately equal an
            # earlier standalone upload, and append idempotency is
            # per-table inside ``commit_append``.
            # Writing rows into one table is a write to that asset, so its
            # narrowing audience applies on top of the project capability.
            verify_asset_capability(
                session,
                project_id=project_id,
                asset_kind=AssetKind.DATATABLE,
                asset_id=append_to_table_id,
                user=user,
                required_capability="asset.write.content",
                detail="append_to_table_id not found in this project",
            )
            target = visible_table_or_none(session, append_to_table_id)
            if target is None or target.project_id != project_id:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="append_to_table_id not found in this project",
                )
            if target.archived_at is not None:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="append target is archived; unarchive it first",
                )
        elif replace_table_id is not None:
            # Writing rows into one table is a write to that asset, so its
            # narrowing audience applies on top of the project capability.
            verify_asset_capability(
                session,
                project_id=project_id,
                asset_kind=AssetKind.DATATABLE,
                asset_id=replace_table_id,
                user=user,
                required_capability="asset.write.content",
                detail="replace_table_id not found in this project",
            )
            # Same optimisation as appends: fail the request, not the job.
            # The worker re-checks through the same function as the authority.
            try:
                replace_target(session, datatable_id=replace_table_id, project_id=project_id)
            except ReplaceTargetNotFound as exc:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
            except ReplaceTargetError as exc:
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
        else:
            # Pre-enqueue dedup. The worker runs the same check inside
            # `create_table_from_dataframe` as a safety net (concurrent
            # uploads of the same bytes both pass this branch but only
            # one wins the partial unique index), so this is an
            # optimisation, not a correctness gate. The DB index is
            # the authority.
            existing = find_datatable_by_content_hash(session, project_id, content_hash)
            if existing is not None:
                logger.info(
                    "Upload deduped for project=%s content_hash=%s -> existing %s",
                    project_id,
                    content_hash,
                    existing.id,
                )
                return TableUploadJobResponse(
                    job_id=None,
                    status="deduped",
                    deduped=True,
                    existing_table_id=existing.id,
                )

    with get_session() as session:
        job = IngestionJob(
            project_id=project_id,
            started_by=parse_actor(user),
            job_type="datatable_upload",
            total_files=1,
        )
        session.add(job)
        session.commit()
        session.refresh(job)
        job_id = job.id

    staging_key = f"datatable-upload:{job_id}"
    # Module-attribute call so the conftest's `redis_client` fixture
    # (which monkeypatches `backend.core.clients.redis.get_redis`)
    # actually reaches us; a `from … import get_redis` would have
    # baked a stale reference at module load.
    _redis_module.get_redis().setex(staging_key, STAGING_TTL_SECONDS, data)

    # Pass the pre-computed content_hash to the worker so it doesn't
    # have to re-hash the staged bytes on the worker thread. SHA-256
    # of a max_upload_bytes blob isn't free (~15-30 ms per 100 MB).
    process_datatable_upload.send(
        job_id=str(job_id),
        staging_key=staging_key,
        display_name=name,
        filename=filename,
        content_hash=content_hash,
        append_to_table_id=str(append_to_table_id) if append_to_table_id else None,
        project_branch_id=current_project_branch_argument(),
        replace_table_id=str(replace_table_id) if replace_table_id else None,
        library_destination=destination.as_payload(),
    )

    logger.info("Enqueued datatable upload job %s for %s", job_id, filename)
    return TableUploadJobResponse(job_id=job_id, status="pending")
