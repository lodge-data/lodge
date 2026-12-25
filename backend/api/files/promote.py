"""Promotion routes for turning generic files into semantic assets."""

from __future__ import annotations

import asyncio
import logging
import uuid
from hashlib import sha256
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, status
from sqlmodel import select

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
from backend.core.ingestion.categories import classify
from backend.core.ingestion.filefilter import should_allow_file
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.models.assets.edges import EMITTER_KIND_USER_DIRECT, AssetEdge, EmitterEnvelope
from backend.modules.assets import AssetKind
from backend.modules.lineage import record_edge

from .common import file_or_404, project_tenant_id_or_404, read_blob
from .schemas import FilePromotedAssetRead, FilePromotionResult

router = APIRouter()
logger = logging.getLogger(__name__)

_PROMOTABLE_CATEGORIES = {"documents", "spreadsheets", "video"}
INDEXING_BLOCKED = (
    "No search model is connected to this organization yet, so this document "
    "waits to be indexed and stays out of search."
)


@router.post("/{file_id}/promote", response_model=FilePromotionResult)
async def promote_file_asset(
    project_id: uuid.UUID,
    file_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
    defer_processing: bool = False,
) -> FilePromotionResult:
    """Promote a stored file into its semantic asset kind.

    Synchronous by default. Interactive user sessions may set
    ``defer_processing=true`` for documents to receive ``status=pending``
    and a durable ``job_id`` before extraction and indexing finish.
    """
    with get_session() as session:
        authority = verify_file_creation(session, project_id, user)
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
        file_asset = file_or_404(session, project_id, file_id)
        if not authority.can("asset.write.content") and file_asset.created_by != actor_id:
            raise HTTPException(404, "File not found")
        file_id = file_asset.id
        filename = file_asset.filename
        content_type = file_asset.content_type or "application/octet-stream"
        display_name = file_asset.name or file_asset.filename
        tenant_id = project_tenant_id_or_404(session, project_id)
        blob_key = file_asset.blob_key
        size_bytes = file_asset.size_bytes
        project_branch_id = current_project_branch_id()

    category = classify(content_type, filename)
    if category not in _PROMOTABLE_CATEGORIES:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail="File type cannot be promoted",
        )
    allowed, reason = should_allow_file(filename)
    if not allowed:
        logger.info("Promotion rejected for %s: %s", file_id, reason)
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail="File type cannot be promoted",
        )
    if not blob_key:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="File has no stored bytes to promote",
        )

    if category == "video":
        if size_bytes <= 0:
            raise HTTPException(status_code=400, detail="File blob is empty")
        return _promote_to_video(
            project_id=project_id,
            file_id=file_id,
            actor_id=actor_id,
            tenant_id=tenant_id,
            project_branch_id=project_branch_id,
            display_name=display_name,
            content_type=content_type,
            size_bytes=size_bytes,
        )

    if category == "documents" and defer_processing:
        from .deferred_promotion import enqueue_document_promotion

        if size_bytes <= 0 or size_bytes > settings.max_upload_bytes:
            raise HTTPException(413, "File is empty or exceeds the document processing size limit")
        return await _with_indexing_status(
            enqueue_document_promotion(project_id, file_id, actor_id, user)
        )

    if size_bytes > settings.max_upload_bytes:
        raise HTTPException(413, "File exceeds the processing size limit")
    data = read_blob(blob_key, tenant_id=tenant_id, project_id=project_id)
    if not data:
        raise HTTPException(status_code=400, detail="File blob is empty")
    if len(data) > settings.max_upload_bytes:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"File too large (max {settings.max_upload_bytes // 1024 // 1024} MB)",
        )

    if category == "documents":
        return await _with_indexing_status(
            await _promote_to_document(
                project_id=project_id,
                file_id=file_id,
                actor_id=actor_id,
                tenant_id=tenant_id,
                filename=filename,
                content_type=content_type,
                display_name=display_name,
                data=data,
            )
        )
    return _promote_to_datatables(
        project_id=project_id,
        file_id=file_id,
        actor_id=actor_id,
        tenant_id=tenant_id,
        filename=filename,
        data=data,
    )


async def _with_indexing_status(result: FilePromotionResult) -> FilePromotionResult:
    """Say why a document will not be indexed when no search model is connected.

    The document is kept either way and is indexed once a model is connected.
    Telling the person at upload time keeps a document that waits for a search
    model from looking stuck.
    """
    try:
        # Blocking database lookup; to_thread carries the tenant context.
        connected = await asyncio.to_thread(_search_model_connected)
    except RuntimeError:
        # A model that is set up but failing is not fixed in AI settings.
        logger.warning("Search model lookup failed after a document upload", exc_info=True)
        return result
    if not connected:
        result.indexing_blocked = INDEXING_BLOCKED
    return result


def _search_model_connected() -> bool:
    from backend.core.embeddings.tenant_routing import search_model_connected

    with get_session() as session:
        return search_model_connected(session)


def _promote_to_video(
    *,
    project_id: uuid.UUID,
    file_id: uuid.UUID,
    actor_id: uuid.UUID,
    tenant_id: Optional[uuid.UUID],
    project_branch_id: Optional[uuid.UUID],
    display_name: str,
    content_type: str,
    size_bytes: int,
) -> FilePromotionResult:
    """Register a semantic video while keeping the File as byte authority."""
    from backend.models.video import VideoAsset
    from backend.modules.assets.lifecycle import apply_asset_lifecycle
    from backend.modules.assets.lifecycle_events import publish_asset_created

    with get_session() as session:
        existing = session.scalars(
            select(VideoAsset).where(
                VideoAsset.source_file_id == file_id,
                VideoAsset.project_branch_id == project_branch_id,
            )
        ).first()
        created = existing is None
        video = existing or VideoAsset(
            project_id=project_id,
            tenant_id=tenant_id,
            project_branch_id=project_branch_id,
            name=display_name,
            source_file_id=file_id,
            content_type=content_type,
            size_bytes=size_bytes,
            created_by=actor_id,
        )
        if created:
            session.add(video)
            session.flush()
            publish_asset_created(
                session,
                asset_kind=AssetKind.VIDEO,
                asset_id=video.id,
                project_id=project_id,
                tenant_id=tenant_id,
                actor_id=actor_id,
                payload={"name": video.name, "source_file_id": str(file_id)},
            )
        elif video.archived_at is not None:
            apply_asset_lifecycle(
                session,
                kind=AssetKind.VIDEO,
                asset_id=video.id,
                project_id=project_id,
                action="restore",
                actor_id=actor_id,
            )
        record_edge(
            session,
            upstream_kind=AssetKind.FILE,
            upstream_id=file_id,
            downstream_kind=AssetKind.VIDEO,
            downstream_id=video.id,
            edge_type="derived_from",
            edge_metadata={"kind": "video_registration"},
            tenant_id=tenant_id,
            created_by=actor_id,
            emitter=EmitterEnvelope(
                emitter_kind=EMITTER_KIND_USER_DIRECT,
                user_id=actor_id,
                tool_name="file_promotion",
            ),
        )
        session.commit()
        return FilePromotionResult(
            target_kind=AssetKind.VIDEO.value,
            status="created" if created else "existing",
            assets=[
                FilePromotedAssetRead(
                    kind=AssetKind.VIDEO.value,
                    id=video.id,
                    name=video.name,
                )
            ],
        )


async def _promote_to_document(
    *,
    project_id: uuid.UUID,
    file_id: uuid.UUID,
    actor_id: uuid.UUID,
    tenant_id: Optional[uuid.UUID],
    filename: str,
    content_type: str,
    display_name: str,
    data: bytes,
) -> FilePromotionResult:
    """Run the file through document ingestion and link the Document."""
    from backend.core.ingestion.pipeline_registry import (
        IngestionPipelineUnavailable,
        get_ingestion_pipeline,
    )

    try:
        pipeline = get_ingestion_pipeline()
    except IngestionPipelineUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    from backend.modules.files.document_promotion import promote_document

    try:
        result = await promote_document(
            pipeline=pipeline,
            session_factory=get_session,
            project_id=project_id,
            file_id=file_id,
            actor_id=actor_id,
            tenant_id=tenant_id,
            filename=filename,
            content_type=content_type,
            display_name=display_name,
            data=data,
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return FilePromotionResult.model_validate(result)


def _promotion_table_hash(data: bytes, suffix: Optional[str]) -> str:
    """Deterministic per-table idempotency hash."""
    if not suffix:
        return sha256(data).hexdigest()
    return sha256(data + b"\x00" + suffix.encode("utf-8")).hexdigest()


def _promote_to_datatables(
    *,
    project_id: uuid.UUID,
    file_id: uuid.UUID,
    actor_id: uuid.UUID,
    tenant_id: Optional[uuid.UUID],
    filename: str,
    data: bytes,
) -> FilePromotionResult:
    """Materialize the file's bytes as DataTables and link them to the File."""
    from backend.core.ingestion.structured_tables import parse_file_tables
    from backend.core.tables.ingestion.core import create_table_from_dataframe
    from backend.core.tables.producers import UPLOAD_PRODUCER_KIND

    try:
        parsed_tables = parse_file_tables(data, filename)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Promotion parse failed for %s: %s", file_id, exc)
        raise HTTPException(
            status_code=422,
            detail=f"Could not parse file: {type(exc).__name__}",
        ) from None
    if not parsed_tables:
        raise HTTPException(status_code=422, detail="No materializable tables found")

    with get_session() as session:
        already_linked: set[uuid.UUID] = set(
            session.exec(
                select(AssetEdge.downstream_id).where(
                    AssetEdge.upstream_kind == AssetKind.FILE.value,
                    AssetEdge.upstream_id == file_id,
                    AssetEdge.downstream_kind == AssetKind.DATATABLE.value,
                    AssetEdge.edge_type == "produces",
                )
            ).all()
        )

        assets: list[FilePromotedAssetRead] = []
        created_any = False
        for parsed in parsed_tables:
            try:
                table = create_table_from_dataframe(
                    session=session,
                    project_id=project_id,
                    display_name=parsed.display_name,
                    df=parsed.dataframe,
                    source_filename=parsed.source_filename,
                    content_hash=_promotion_table_hash(data, parsed.source_path_suffix),
                    # A person uploaded this file, so its tables take a newer
                    # upload of the same file as their next version.
                    producer_kind=UPLOAD_PRODUCER_KIND,
                )
            except Exception as exc:  # noqa: BLE001
                session.rollback()
                logger.warning(
                    "Promotion create_table failed for file=%s sheet=%s: %s",
                    file_id,
                    parsed.sheet_name,
                    exc,
                )
                raise HTTPException(
                    status_code=422,
                    detail=f"Table creation failed: {type(exc).__name__}",
                ) from None
            if table.id not in already_linked:
                created_any = True
            record_edge(
                session,
                upstream_kind=AssetKind.FILE,
                upstream_id=file_id,
                downstream_kind=AssetKind.DATATABLE,
                downstream_id=table.id,
                edge_type="produces",
                edge_metadata={
                    "kind": "structured_table_extraction",
                    "source": "file_promotion",
                    "source_filename": filename,
                    "sheet_name": parsed.sheet_name,
                    "sheet_index": parsed.sheet_index,
                    "table_index": parsed.table_index,
                    "table_count": parsed.table_count,
                },
                downstream_locator={"table_index": parsed.table_index},
                tenant_id=tenant_id,
                created_by=actor_id,
                emitter=EmitterEnvelope(
                    emitter_kind=EMITTER_KIND_USER_DIRECT,
                    user_id=actor_id,
                    tool_name="file_promotion",
                ),
            )
            session.commit()
            assets.append(
                FilePromotedAssetRead(
                    kind=AssetKind.DATATABLE.value,
                    id=table.id,
                    name=table.display_name,
                    sheet_name=parsed.sheet_name,
                    row_count=table.row_count,
                )
            )

        return FilePromotionResult(
            target_kind=AssetKind.DATATABLE.value,
            status="created" if created_any else "existing",
            assets=assets,
        )
