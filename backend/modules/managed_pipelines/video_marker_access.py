"""Admit timeline writes and entity links for governed pipeline video steps."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Any

from fastapi import HTTPException
from sqlmodel import Session

from backend.core.agent.project_capabilities import project_capabilities_or_none
from backend.core.auth.asset_capability import verify_asset_capability
from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_visibility import is_main_owned
from backend.models.assets.edges import EmitterEnvelope
from backend.models.file_asset import FileAsset
from backend.models.pipelines import (
    ManagedPipelineDefinition,
    ManagedPipelineRun,
    ManagedPipelineRunNode,
    ManagedPipelineTrigger,
)
from backend.models.projects.projects import Project
from backend.models.video import VideoAsset, VideoWorkspace
from backend.modules.assets import AssetKind
from backend.modules.assets.video_workspace_open import (
    create_video_workspace,
    find_video_workspace,
    restore_video_workspace,
)
from backend.modules.managed_pipelines.errors import ManagedPipelineValidationError
from backend.modules.managed_pipelines.property_writeback_lookup import entities_by_key, match_key
from backend.modules.managed_pipelines.property_writeback_values import cell
from backend.modules.permissions.data_access.operation_requirements import denied_operations

if TYPE_CHECKING:
    from backend.modules.managed_pipelines.video_markers_runtime import VideoMarkerSettings


def _approved_upload_run(
    session: Session,
    project: Project,
    user: AuthUser,
    actor: uuid.UUID,
    run_id: uuid.UUID | None,
    run_node_id: uuid.UUID | None,
    video: VideoAsset,
) -> bool:
    if (
        project_capabilities_or_none(session, project.id, user, "asset.upload", "pipeline.run")
        is None
    ):
        return False
    if run_id is None or run_node_id is None or video.created_by != actor:
        return False
    source = session.get(FileAsset, video.source_file_id)
    run = session.get(ManagedPipelineRun, run_id)
    node = session.get(ManagedPipelineRunNode, run_node_id)
    if (
        source is None
        or source.project_id != project.id
        or source.created_by != actor
        or run is None
        or node is None
    ):
        return False
    if (
        run.project_id != project.id
        or not is_main_owned(run, session)
        or run.actor_id != actor
        or node.project_id != project.id
        or node.run_id != run.id
        or node.definition_id != run.definition_id
        or node.node_type != "video_annotations"
    ):
        return False
    trigger = session.get(ManagedPipelineTrigger, run.trigger_id) if run.trigger_id else None
    definition = session.get(ManagedPipelineDefinition, run.definition_id)
    return bool(
        trigger
        and definition
        and trigger.definition_id == definition.id
        and trigger.trigger_type == "webhook"
        and trigger.enabled
        and trigger.config.get("allow_app_runs") is True
        and definition.project_id == project.id
        and definition.archived_at is None
        and definition.triggers_enabled
    )


def _writable_workspace(
    session: Session,
    *,
    project: Project,
    video_id: uuid.UUID,
    user: AuthUser,
    actor: uuid.UUID,
    emitter: EmitterEnvelope,
    run_id: uuid.UUID | None,
    run_node_id: uuid.UUID | None,
) -> tuple[VideoAsset, VideoWorkspace]:
    """The video and its workspace, locked, after the gates a person's edit passes."""

    from backend.core.policies.compliance_gates import (
        verify_project_export_controls,
        verify_project_irb_active,
    )
    from backend.core.policies.project_policy import ProjectPolicyOperation

    writer = (
        project_capabilities_or_none(session, project.id, user, "asset.write.content") is not None
    )
    video = session.get(VideoAsset, video_id)
    if video is None or video.project_id != project.id or video.archived_at is not None:
        raise ManagedPipelineValidationError("video_id is not a live video in this project")
    if not writer and not _approved_upload_run(
        session, project, user, actor, run_id, run_node_id, video
    ):
        raise ManagedPipelineValidationError(
            "the pipeline's actor may not edit videos in this project"
        )
    workspace = find_video_workspace(session, video.id)
    try:
        verify_project_irb_active(
            session, project.id, operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT
        )
        verify_project_export_controls(
            session, project.id, user, operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT
        )
        verify_asset_capability(
            session,
            project_id=project.id,
            asset_kind=AssetKind.VIDEO,
            asset_id=video.id,
            user=user,
            required_capability="asset.read.content",
        )
        if workspace is not None:
            verify_asset_capability(
                session,
                project_id=project.id,
                asset_kind=AssetKind.VIDEO_WORKSPACE,
                asset_id=workspace.id,
                user=user,
                required_capability="asset.write.content" if writer else "asset.read.content",
            )
            if not writer and denied_operations(
                session, project.id, AssetKind.VIDEO_WORKSPACE, [workspace.id], "write"
            ).get(workspace.id):
                raise HTTPException(404, "Video markers are restricted")
    except HTTPException as exc:
        raise ManagedPipelineValidationError(
            f"the pipeline's actor may not write this video's markers: {exc.detail}"
        ) from exc

    if workspace is None:
        workspace = create_video_workspace(session, video=video, actor_id=actor, emitter=emitter)
        return video, workspace
    if workspace.archived_at is not None:
        restore_video_workspace(session, workspace, actor_id=actor)
    # Re-read under a row lock: a person saving the same workspace waits, and
    # the markers they kept are the ones this write keeps.
    session.refresh(workspace, with_for_update=True)
    return video, workspace


def _entity_ids(
    session: Session,
    project: Project,
    settings: VideoMarkerSettings,
    rows: list[dict[str, Any]],
) -> tuple[dict[str, uuid.UUID], set[str]]:
    if settings.match is None:
        return {}, set()
    assert settings.entity_type is not None  # a match is parsed only alongside a type
    keys = [
        key
        for key in (
            match_key(cell(row, settings.match.match_field), settings.match.match_by)
            for row in rows
        )
        if key
    ]
    if not keys:
        return {}, set()
    entities, ambiguous = entities_by_key(
        session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type=settings.entity_type,
        match_by=settings.match.match_by,
        match_property=settings.match.match_property,
        keys=keys,
    )
    return {key: entity.id for key, entity in entities.items()}, ambiguous
