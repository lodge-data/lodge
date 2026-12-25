"""Read authorization for the videos a model run binds.

A runner receives the video's bytes, so admitting a run that binds a video
requires exactly what reading those bytes requires: the video's audience must
admit the caller, and the caller must pass ``readable_file_or_404`` for its
source file. Every denial is the same non-disclosing 404.
"""

from __future__ import annotations

import uuid

from fastapi import HTTPException, status
from sqlmodel import Session

from backend.api.deps import (
    ProjectPolicyOperation,
    verify_asset_capability,
    verify_project_capability,
    verify_project_export_controls,
    verify_project_irb_active,
)
from backend.api.files.access import readable_file_or_404
from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_scope import visible_scoped_row_or_none
from backend.models.modeling.lifecycle import ModelAsset, ModelVersion
from backend.models.video import VideoAsset
from backend.modules.assets import AssetKind
from backend.modules.modeling.contracts import ModelRunCreate
from backend.modules.modeling.run_inputs import AuthorizedVideo


def authorize_video(
    session: Session, *, project_id: uuid.UUID, video_id: uuid.UUID, user: AuthUser
) -> AuthorizedVideo:
    """The video and its source file, if ``user`` may read the bytes a runner would receive."""
    video = session.get(VideoAsset, video_id)
    if video is None or video.project_id != project_id or video.archived_at is not None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Video not found")
    verify_asset_capability(
        session,
        project_id=project_id,
        asset_kind=AssetKind.VIDEO,
        asset_id=video.id,
        user=user,
        required_capability="asset.read.content",
        detail="Video not found",
    )
    file_asset = readable_file_or_404(session, project_id, video.source_file_id, user)
    return AuthorizedVideo(video=video, file=file_asset)


def authorized_run_videos(
    session: Session, *, model: ModelAsset, body: ModelRunCreate, user: AuthUser
) -> dict[uuid.UUID, AuthorizedVideo]:
    return {
        binding.video_id: authorize_video(
            session, project_id=model.project_id, video_id=binding.video_id, user=user
        )
        for binding in body.inputs
        if binding.kind == "video" and binding.video_id is not None
    }


def require_release_for_unapproved_code(
    session: Session, *, model: ModelAsset, body: ModelRunCreate, user: AuthUser
) -> None:
    """Running code nobody approved on a runner is what approving it would allow.

    A runner executes a bundle with its host's access. Approval is the gate for that, so starting
    an evaluation or training run of a version that is not approved, or of a draft laid over any
    version, needs the release capability.
    """
    if model.task_type != "video_events" or body.source_model_version_id is None:
        return
    version = visible_scoped_row_or_none(session, ModelVersion, body.source_model_version_id)
    draft_run = body.source_draft_revision is not None
    if draft_run or (version is not None and version.state != "approved"):
        verify_project_capability(
            session,
            model.project_id,
            user,
            "model.release",
            detail="Running a version that is not approved needs the release capability",
        )


def verify_model_run_policies(
    session: Session, *, model: ModelAsset, body: ModelRunCreate, user: AuthUser
) -> None:
    """The project policies and code-approval rule every model run start passes.

    A pipeline model step calls this after the actor's capability on the model, so a run it starts
    meets the same research, export and approval gates as one started through the runs API. That
    route makes the same three calls itself, because the API surface contract wants its proof
    helpers visible at the route boundary; keep the two in step.
    """
    verify_project_irb_active(
        session,
        model.project_id,
        operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
    )
    verify_project_export_controls(
        session,
        model.project_id,
        user,
        operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
    )
    require_release_for_unapproved_code(session, model=model, body=body, user=user)


__all__ = [
    "authorize_video",
    "authorized_run_videos",
    "require_release_for_unapproved_code",
    "verify_model_run_policies",
]
