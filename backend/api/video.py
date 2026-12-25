"""Governed video assets and their time-addressed workspace API."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, literal, tuple_
from sqlalchemy import select as sa_select
from sqlmodel import col, select

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    parse_actor,
    verify_asset_capability,
    verify_project_capability,
    verify_project_export_controls,
    verify_project_irb_active,
)
from backend.api.video_folder_listing import videos_in_folder
from backend.api.video_marker_corrections import save_with_marker_corrections
from backend.core.auth.base import AuthUser
from backend.models.assets.edges import (
    EMITTER_KIND_SYSTEM,
    EMITTER_KIND_USER_DIRECT,
    EmitterEnvelope,
)
from backend.models.assets.provenance_operations import (
    ORIGIN_DETERMINISTIC_SYSTEM,
    ORIGIN_HUMAN_AUTHORED,
)
from backend.models.projects.projects import Project
from backend.models.video import (
    VideoAnnotation,
    VideoAsset,
    VideoAssetRead,
    VideoAssetTechnicalUpdate,
    VideoWorkspace,
    VideoWorkspaceRead,
    VideoWorkspaceSummaryRead,
    VideoWorkspaceUpdate,
)
from backend.modules.assets import AssetKind
from backend.modules.assets.lifecycle import apply_asset_lifecycle
from backend.modules.assets.video_annotation_links import (
    annotation_exceeds_duration,
    validate_annotation_entity_links,
)
from backend.modules.assets.video_workspace_open import (
    create_video_workspace,
    find_video_workspace,
    restore_video_workspace,
)
from backend.modules.provenance.mutation_gateway import record_asset_state_write

router = APIRouter(tags=["video"])


def _video_or_404(session, video_id: uuid.UUID) -> VideoAsset:
    row = session.get(VideoAsset, video_id)
    if row is None or row.archived_at is not None:
        raise HTTPException(status_code=404, detail="Video not found")
    return row


def _workspace_or_404(session, workspace_id: uuid.UUID) -> VideoWorkspace:
    row = session.get(VideoWorkspace, workspace_id)
    if row is None or row.archived_at is not None:
        raise HTTPException(status_code=404, detail="Video workspace not found")
    return row


def _read_workspace(session, row: VideoWorkspace) -> VideoWorkspaceRead:
    video = session.get(VideoAsset, row.video_id)
    if video is None:
        raise HTTPException(status_code=500, detail="Video workspace source is missing")
    return VideoWorkspaceRead(
        id=row.id,
        project_id=row.project_id,
        video_id=row.video_id,
        name=row.name,
        description=row.description,
        transcript_text=row.transcript_text,
        annotations=[VideoAnnotation.model_validate(item) for item in row.annotations_json],
        settings_json=row.settings_json,
        source_file_id=video.source_file_id,
        content_type=video.content_type,
        size_bytes=video.size_bytes,
        duration_seconds=video.duration_seconds,
        width=video.width,
        height=video.height,
        created_at=row.created_at,
        updated_at=row.updated_at,
        archived_at=row.archived_at,
    )


@router.get("/projects/{project_id}/videos", response_model=list[VideoAssetRead])
def list_videos(
    project_id: uuid.UUID,
    include_archived: bool = Query(default=False),
    limit: int | None = Query(default=None, ge=1, le=500),
    owned_in_folder: uuid.UUID | None = Query(default=None),
    in_folder: uuid.UUID | None = Query(default=None),
    after: uuid.UUID | None = Query(default=None),
    user: AuthUser = Depends(get_current_user),
) -> list[VideoAssetRead]:
    with get_session() as session:
        verify_project_capability(session, project_id, user, "asset.read.metadata")
        if session.get(Project, project_id) is None:
            raise HTTPException(status_code=404, detail="Project not found")
        stmt = select(VideoAsset).where(VideoAsset.project_id == project_id)
        if not include_archived:
            stmt = stmt.where(col(VideoAsset.archived_at).is_(None))
        if owned_in_folder is not None and in_folder is not None:
            raise HTTPException(status_code=422, detail="Choose one folder filter")
        folder_id = owned_in_folder or in_folder
        if folder_id is not None:
            stmt = videos_in_folder(
                session, stmt, project_id, folder_id, user, owned_only=owned_in_folder is not None
            )
            if after is not None:
                cursor = session.scalars(stmt.where(VideoAsset.id == after)).first()
                if cursor is None:
                    raise HTTPException(status_code=404, detail="Video cursor not found")
                stmt = stmt.where(
                    tuple_(col(VideoAsset.created_at), col(VideoAsset.id))
                    < tuple_(literal(cursor.created_at), literal(cursor.id))
                )
            stmt = stmt.order_by(col(VideoAsset.created_at).desc(), col(VideoAsset.id).desc())
        else:
            if after is not None:
                raise HTTPException(status_code=422, detail="Video cursor requires a folder")
            stmt = stmt.order_by(col(VideoAsset.updated_at).desc(), col(VideoAsset.id).desc())
        if limit is not None:
            stmt = stmt.limit(limit)
        rows = session.scalars(stmt).all()
        return [VideoAssetRead.model_validate(row) for row in rows]


@router.get("/projects/{project_id}/videos/{video_id}", response_model=VideoAssetRead)
def get_video(
    project_id: uuid.UUID,
    video_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> VideoAssetRead:
    with get_session() as session:
        row = _video_or_404(session, video_id)
        if row.project_id != project_id:
            raise HTTPException(status_code=404, detail="Video not found")
        verify_asset_capability(
            session,
            project_id=project_id,
            asset_kind=AssetKind.VIDEO,
            asset_id=row.id,
            user=user,
            required_capability="asset.read.metadata",
            detail="Video not found",
        )
        return VideoAssetRead.model_validate(row)


@router.patch("/projects/{project_id}/videos/{video_id}", response_model=VideoAssetRead)
def update_video_technical_metadata(
    project_id: uuid.UUID,
    video_id: uuid.UUID,
    body: VideoAssetTechnicalUpdate,
    user: AuthUser = Depends(get_current_user),
) -> VideoAssetRead:
    """Persist browser-observed media metadata after the source loads."""

    with get_session() as session:
        row = _video_or_404(session, video_id)
        if row.project_id != project_id:
            raise HTTPException(status_code=404, detail="Video not found")
        verify_asset_capability(
            session,
            project_id=project_id,
            asset_kind=AssetKind.VIDEO,
            asset_id=row.id,
            user=user,
            required_capability="asset.write.content",
            detail="Video not found",
        )
        verify_project_irb_active(
            session, project_id, operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT
        )
        verify_project_export_controls(
            session,
            project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        changed = body.model_dump(exclude_unset=True)
        if not changed:
            return VideoAssetRead.model_validate(row)
        record_asset_state_write(
            session,
            target_kind=AssetKind.VIDEO,
            target_id=row.id,
            project_id=row.project_id,
            tenant_id=row.tenant_id,
            actor_id=parse_actor(user),
            operation_type="technical_metadata_observed",
            tool_name="video.patch_metadata",
            unit_key="asset:technical_metadata",
            locator={},
            origin_class=ORIGIN_DETERMINISTIC_SYSTEM,
            emitter=EmitterEnvelope(
                emitter_kind=EMITTER_KIND_SYSTEM,
                user_id=parse_actor(user),
                tool_name="video.browser_metadata",
            ),
        )
        for field, value in changed.items():
            setattr(row, field, value)
        session.add(row)
        session.commit()
        session.refresh(row)
        return VideoAssetRead.model_validate(row)


@router.get("/video-workspaces", response_model=list[VideoWorkspaceSummaryRead])
def list_video_workspaces(
    project_id: uuid.UUID = Query(...),
    limit: int | None = Query(default=None, ge=1, le=500),
    user: AuthUser = Depends(get_current_user),
) -> list[VideoWorkspaceSummaryRead]:
    with get_session() as session:
        verify_project_capability(session, project_id, user, "asset.read.metadata")
        if session.get(Project, project_id) is None:
            raise HTTPException(status_code=404, detail="Project not found")
        # The summary carries only a count and a boolean, so measure both
        # in SQL. Selecting whole rows would drag every transcript in the
        # project out of Postgres to compute two scalars, and this list
        # backs the workspace launcher's "Browse existing".
        summary_columns: list[Any] = [
            VideoWorkspace.id,
            VideoWorkspace.project_id,
            VideoWorkspace.video_id,
            VideoWorkspace.name,
            VideoWorkspace.description,
            func.jsonb_array_length(col(VideoWorkspace.annotations_json)).label("annotation_count"),
            (func.length(col(VideoWorkspace.transcript_text)) > 0).label("has_transcript"),
            VideoWorkspace.created_at,
            VideoWorkspace.updated_at,
            VideoWorkspace.archived_at,
        ]
        stmt = (
            sa_select(*summary_columns)
            .where(
                col(VideoWorkspace.project_id) == project_id,
                col(VideoWorkspace.archived_at).is_(None),
            )
            .order_by(col(VideoWorkspace.updated_at).desc())
        )
        if limit is not None:
            stmt = stmt.limit(limit)
        rows = session.execute(stmt).all()
        return [
            VideoWorkspaceSummaryRead(
                id=row.id,
                project_id=row.project_id,
                video_id=row.video_id,
                name=row.name,
                description=row.description,
                annotation_count=row.annotation_count,
                has_transcript=row.has_transcript,
                created_at=row.created_at,
                updated_at=row.updated_at,
                archived_at=row.archived_at,
            )
            for row in rows
        ]


@router.post(
    "/projects/{project_id}/video-workspaces/open-video/{video_id}",
    response_model=VideoWorkspaceRead,
)
def open_video_workspace(
    project_id: uuid.UUID,
    video_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> VideoWorkspaceRead:
    with get_session() as session:
        verify_project_capability(session, project_id, user, "asset.write.content")
        verify_project_irb_active(
            session, project_id, operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT
        )
        verify_project_export_controls(
            session,
            project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        video = _video_or_404(session, video_id)
        if video.project_id != project_id:
            raise HTTPException(status_code=404, detail="Video not found")
        verify_asset_capability(
            session,
            project_id=project_id,
            asset_kind=AssetKind.VIDEO,
            asset_id=video.id,
            user=user,
            required_capability="asset.read.content",
            detail="Video not found",
        )
        workspace = find_video_workspace(session, video.id)
        actor_id = parse_actor(user)
        if workspace is not None:
            verify_asset_capability(
                session,
                project_id=project_id,
                asset_kind=AssetKind.VIDEO_WORKSPACE,
                asset_id=workspace.id,
                user=user,
                required_capability="asset.write.content",
                detail="Video workspace not found",
            )
            if workspace.archived_at is not None:
                restore_video_workspace(session, workspace, actor_id=actor_id)
                session.commit()
                session.refresh(workspace)
            return _read_workspace(session, workspace)

        workspace = create_video_workspace(
            session,
            video=video,
            actor_id=actor_id,
            emitter=EmitterEnvelope(
                emitter_kind=EMITTER_KIND_USER_DIRECT,
                user_id=actor_id,
                tool_name="video_workspace.open",
            ),
        )
        session.commit()
        session.refresh(workspace)
        return _read_workspace(session, workspace)


@router.get("/video-workspaces/{workspace_id}", response_model=VideoWorkspaceRead)
def get_video_workspace(
    workspace_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> VideoWorkspaceRead:
    with get_session() as session:
        row = _workspace_or_404(session, workspace_id)
        verify_asset_capability(
            session,
            project_id=row.project_id,
            asset_kind=AssetKind.VIDEO_WORKSPACE,
            asset_id=row.id,
            user=user,
            required_capability="asset.read.content",
            detail="Video workspace not found",
        )
        verify_project_export_controls(
            session,
            row.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
        )
        return _read_workspace(session, row)


@router.patch("/video-workspaces/{workspace_id}", response_model=VideoWorkspaceRead)
def update_video_workspace(
    workspace_id: uuid.UUID,
    body: VideoWorkspaceUpdate,
    user: AuthUser = Depends(get_current_user),
) -> VideoWorkspaceRead:
    with get_session() as session:
        row = _workspace_or_404(session, workspace_id)
        verify_asset_capability(
            session,
            project_id=row.project_id,
            asset_kind=AssetKind.VIDEO_WORKSPACE,
            asset_id=row.id,
            user=user,
            required_capability="asset.write.content",
            detail="Video workspace not found",
        )
        verify_project_irb_active(
            session, row.project_id, operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT
        )
        verify_project_export_controls(
            session,
            row.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        changed = body.model_dump(exclude_unset=True, exclude={"expected_updated_at"})
        if not changed:
            return _read_workspace(session, row)
        video = _video_or_404(session, row.video_id)
        annotations = body.annotations
        if annotations is not None:
            try:
                validate_annotation_entity_links(session, row.project_id, annotations, user)
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
        if annotations is not None:
            for annotation in annotations:
                if annotation_exceeds_duration(
                    annotation.start_seconds, annotation.end_seconds, video.duration_seconds
                ):
                    raise HTTPException(
                        status_code=422,
                        detail="Annotation range exceeds the video duration",
                    )
        record_asset_state_write(
            session,
            target_kind=AssetKind.VIDEO_WORKSPACE,
            target_id=row.id,
            project_id=row.project_id,
            tenant_id=row.tenant_id,
            actor_id=parse_actor(user),
            operation_type="user_edit",
            tool_name="video_workspace.patch",
            unit_key="asset:whole",
            locator={},
            origin_class=ORIGIN_HUMAN_AUTHORED,
        )
        save_with_marker_corrections(session, row, body, user)
        session.refresh(row)
        return _read_workspace(session, row)


@router.delete("/video-workspaces/{workspace_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_video_workspace(
    workspace_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> None:
    with get_session() as session:
        row = _workspace_or_404(session, workspace_id)
        verify_asset_capability(
            session,
            project_id=row.project_id,
            asset_kind=AssetKind.VIDEO_WORKSPACE,
            asset_id=row.id,
            user=user,
            required_capability="asset.write.content",
            detail="Video workspace not found",
        )
        verify_project_irb_active(
            session, row.project_id, operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT
        )
        verify_project_export_controls(
            session,
            row.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        apply_asset_lifecycle(
            session,
            kind=AssetKind.VIDEO_WORKSPACE,
            asset_id=row.id,
            project_id=row.project_id,
            action="archive",
            actor_id=parse_actor(user),
        )
        session.commit()
