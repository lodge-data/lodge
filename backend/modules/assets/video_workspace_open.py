"""Find, restore, or create the one video workspace a video has per branch.

The open-video route and the pipeline step that publishes markers both need
"the workspace for this video". Callers run their own capability and policy
gates first; these helpers only perform the lifecycle writes, in the caller's
transaction.
"""

from __future__ import annotations

import uuid
from typing import Optional

from sqlmodel import Session, select

from backend.models.assets.edges import EmitterEnvelope
from backend.models.video import VideoAsset, VideoWorkspace
from backend.modules.assets import AssetKind
from backend.modules.assets.lifecycle import apply_asset_lifecycle
from backend.modules.assets.lifecycle_events import publish_asset_created
from backend.modules.lineage import record_edge


def find_video_workspace(session: Session, video_id: uuid.UUID) -> Optional[VideoWorkspace]:
    """The video's workspace on the ambient branch, archived or not."""
    statement = select(VideoWorkspace).where(VideoWorkspace.video_id == video_id)
    return session.scalars(statement).first()


def restore_video_workspace(
    session: Session, workspace: VideoWorkspace, *, actor_id: Optional[uuid.UUID]
) -> None:
    apply_asset_lifecycle(
        session,
        kind=AssetKind.VIDEO_WORKSPACE,
        asset_id=workspace.id,
        project_id=workspace.project_id,
        action="restore",
        actor_id=actor_id,
    )


def create_video_workspace(
    session: Session,
    *,
    video: VideoAsset,
    actor_id: Optional[uuid.UUID],
    emitter: EmitterEnvelope,
) -> VideoWorkspace:
    workspace = VideoWorkspace(
        project_id=video.project_id,
        tenant_id=video.tenant_id,
        project_branch_id=video.project_branch_id,
        video_id=video.id,
        name=video.name,
        created_by=actor_id,
    )
    session.add(workspace)
    session.flush()
    publish_asset_created(
        session,
        asset_kind=AssetKind.VIDEO_WORKSPACE,
        asset_id=workspace.id,
        project_id=video.project_id,
        tenant_id=workspace.tenant_id,
        actor_id=actor_id,
        payload={"name": workspace.name, "video_id": str(video.id)},
    )
    record_edge(
        session,
        upstream_kind=AssetKind.VIDEO,
        upstream_id=video.id,
        downstream_kind=AssetKind.VIDEO_WORKSPACE,
        downstream_id=workspace.id,
        edge_type="derived_from",
        tenant_id=workspace.tenant_id,
        created_by=actor_id,
        emitter=emitter,
    )
    return workspace


__all__ = ["create_video_workspace", "find_video_workspace", "restore_video_workspace"]
