"""Single-tag mutation routes."""

from __future__ import annotations

import uuid
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field, field_validator
from sqlmodel import select

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    parse_actor,
    verify_asset_capability,
    verify_project_access,
    verify_project_export_controls,
)
from backend.core.auth.base import AuthUser
from backend.models.assets.tags import AssetTag, validate_color_hex
from backend.modules.events.bus import build_domain_event, publish_and_persist

tag_router = APIRouter()


class TagColorUpdateRequest(BaseModel):
    """Body for ``PATCH /tags/{tag_id}``.

    ``color`` is **required** in the body — must be present even
    when ``null``. Single-field schema avoids the PATCH "merge vs
    replace" ambiguity. Color validation reuses the canonical
    :func:`backend.models.assets.tags.validate_color_hex` so a future
    format change propagates uniformly across every tag write path.

    Label is intentionally NOT patchable on this endpoint — the
    bulk-rename endpoint
    (``POST /projects/{pid}/tags/rename``) is the correct path for
    label changes since it handles the
    ``(project_id, asset_kind, asset_id, label)`` unique-constraint
    collision-merge case.
    """

    color: Optional[str] = Field(..., max_length=32)

    @field_validator("color")
    @classmethod
    def _color_is_hex(cls, value: Optional[str]) -> Optional[str]:
        return validate_color_hex(value)


class TagColorUpdateResponse(BaseModel):
    """Response after a single-tag color update.

    ``changed`` distinguishes a real recolor (``true``, audit event
    emitted) from a same-value no-op (``false``, no audit event).
    """

    id: uuid.UUID
    color: Optional[str]
    changed: bool


@tag_router.patch(
    "/{tag_id}",
    response_model=TagColorUpdateResponse,
)
def update_tag_color(
    tag_id: uuid.UUID,
    body: TagColorUpdateRequest,
    user: AuthUser = Depends(get_current_user),
) -> TagColorUpdateResponse:
    """Update color on one tag by id. Requires access to the tag's project.

    Idempotent: setting the color to its current value returns
    ``{changed: false}`` and emits NO audit event. Distinct from the
    bulk-recolor endpoint's "audit-on-zero" posture — a single-row
    PATCH that the UI's color picker may fire on every open-close
    cycle should not noise the activity feed when nothing actually
    changed. The ``changed`` flag in the response gives the client
    the same signal an event would.

    Setting to a different value emits one
    ``asset.tag.recolored`` DomainEvent (singular row variant —
    distinct from the bulk ``asset.tag.label_recolored`` verb that
    fires for project-wide recolors). Payload carries
    ``{label, old_color, new_color}`` so an auditor reconstructs
    the change without joining against ``asset_tags`` at the audit
    timestamp.
    """
    with get_session() as session:
        # ``with_for_update()`` serializes concurrent PATCHes on the
        # same row so the audit payload's ``old_color`` reflects the
        # actual transition rather than a stale read from a sibling
        # request that already committed.
        tag = session.scalars(
            select(AssetTag).where(AssetTag.id == tag_id).with_for_update()
        ).one_or_none()
        if tag is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tag not found")
        # Pass the same 404 detail to the access check so a caller
        # cannot use the response body to distinguish "tag does not
        # exist" from "tag exists but caller has no access" — would
        # otherwise be a presence oracle for tag UUIDs.
        verify_project_access(session, tag.project_id, user, detail="Tag not found")
        verify_asset_capability(
            session,
            project_id=tag.project_id,
            asset_kind=tag.asset_kind,
            asset_id=tag.asset_id,
            user=user,
            required_capability="asset.write.content",
            detail="Tag not found",
        )
        verify_project_export_controls(
            session,
            tag.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        # Snapshot before mutation for the audit payload.
        old_color = tag.color
        new_color = body.color
        if old_color == new_color:
            return TagColorUpdateResponse(id=tag.id, color=tag.color, changed=False)
        actor_id = parse_actor(user)
        project_id = tag.project_id
        asset_kind = tag.asset_kind
        asset_id = tag.asset_id
        label = tag.label
        tag.color = new_color
        publish_and_persist(
            session,
            build_domain_event(
                verb="asset.tag.recolored",
                actor_id=actor_id,
                project_id=project_id,
                asset_kind=asset_kind,
                asset_id=asset_id,
                payload={
                    "label": label,
                    "old_color": old_color,
                    "new_color": new_color,
                },
            ),
        )
        session.commit()
        return TagColorUpdateResponse(id=tag_id, color=new_color, changed=True)


@tag_router.delete(
    "/{tag_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_tag(
    tag_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> None:
    """Remove one tag by id. Requires access to the tag's project."""
    with get_session() as session:
        tag = session.scalars(select(AssetTag).where(AssetTag.id == tag_id)).one_or_none()
        if tag is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tag not found")
        # Pass the same 404 detail to the access check so a caller
        # cannot use the response body to distinguish "tag does not
        # exist" from "tag exists but caller has no access" — would
        # otherwise be a presence oracle for tag UUIDs.
        verify_project_access(session, tag.project_id, user, detail="Tag not found")
        verify_asset_capability(
            session,
            project_id=tag.project_id,
            asset_kind=tag.asset_kind,
            asset_id=tag.asset_id,
            user=user,
            required_capability="asset.write.content",
            detail="Tag not found",
        )
        verify_project_export_controls(
            session,
            tag.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        actor_id = parse_actor(user)
        # Capture fields BEFORE delete for the audit payload.
        project_id = tag.project_id
        asset_kind = tag.asset_kind
        asset_id = tag.asset_id
        label = tag.label
        session.delete(tag)
        publish_and_persist(
            session,
            build_domain_event(
                verb="asset.tag.removed",
                actor_id=actor_id,
                project_id=project_id,
                asset_kind=asset_kind,
                asset_id=asset_id,
                payload={"label": label},
            ),
        )
        session.commit()


__all__ = ["tag_router"]
