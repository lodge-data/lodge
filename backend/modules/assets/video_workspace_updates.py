"""Claim a video version atomically while retaining ordinary audited ORM writes."""

from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy import update
from sqlmodel import Session, col

from backend.models.base import utcnow
from backend.models.video import VideoAnnotation, VideoWorkspace, VideoWorkspaceUpdate
from backend.modules.assets.video_annotation_links import owned_marker_sources


def _utc(value: datetime) -> datetime:
    return (
        value.replace(tzinfo=timezone.utc)
        if value.tzinfo is None
        else value.astimezone(timezone.utc)
    )


def save_workspace_update(
    session: Session, authorized: VideoWorkspace, body: VideoWorkspaceUpdate
) -> list[VideoAnnotation] | None:
    """Claim the expected version, then retain ordinary ORM writes and hooks.

    Call after the capability/policy gates and provenance gateway. The claim
    holds the workspace until commit, in the same provenance-unit then
    workspace lock order as other writers. Content changes still pass through
    the normal ORM branch ledger and mutation hooks. Returns the saved
    markers when the edit replaced them, else None.
    """
    if body.expected_updated_at is not None:
        claimed = session.execute(
            update(VideoWorkspace)
            .where(
                col(VideoWorkspace.id) == authorized.id,
                col(VideoWorkspace.project_id) == authorized.project_id,
                col(VideoWorkspace.archived_at).is_(None),
                col(VideoWorkspace.updated_at) == _utc(body.expected_updated_at),
            )
            .values(updated_at=utcnow())
            .returning(col(VideoWorkspace.id))
            .execution_options(synchronize_session=False)
        ).scalar_one_or_none()
        if claimed is None:
            session.rollback()
            raise HTTPException(
                status_code=409, detail="Video changed since it was loaded. Reload before saving."
            )
    if body.name is not None:
        authorized.name = body.name.strip()
    if body.description is not None:
        authorized.description = body.description.strip() or None
    if body.transcript_text is not None:
        authorized.transcript_text = body.transcript_text
    annotations = None
    if body.annotations is not None:
        annotations = owned_marker_sources(authorized.annotations_json or [], body.annotations)
        authorized.annotations_json = [item.model_dump(mode="json") for item in annotations]
    session.add(authorized)
    return annotations
