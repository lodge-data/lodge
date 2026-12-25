"""Per-asset comment endpoints.

POST   /api/assets/{asset_kind}/{asset_id}/comments
       Post a comment. Body: {"body": "..."}.
       Project access required.

GET    /api/assets/{asset_kind}/{asset_id}/comments
       List comments oldest-first. Project access required.
       Soft-deleted rows hidden by default.

PATCH  /api/comments/{comment_id}
       Edit a comment. Author only.

DELETE /api/comments/{comment_id}
       Soft-delete a comment. Author OR admin.
"""

from __future__ import annotations

import logging
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status

from backend.api.asset_comments.assets import resolve_asset_for_comment
from backend.api.asset_comments.schemas import (
    CommentCountEntry,
    CommentCreateRequest,
    CommentEditRequest,
    CommentRead,
    MentionableUserOut,
)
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
from backend.core.auth.base import AuthUser
from backend.models.projects.projects import Project as ProjectModel
from backend.modules.comments import (
    CommentAccessDeniedError,
    CommentNotFoundError,
    InvalidCommentError,
    count_comments_by_asset,
    count_replies_by_parent,
    delete_comment,
    edit_comment,
    extract_mention_tokens,
    list_asset_comments,
    list_mentionable_users,
    notify_mention_recipients,
    post_comment,
    resolve_mentions_to_users,
    resolve_tokens_to_users,
)
from backend.modules.notifications.access import recipients_who_can_read

logger = logging.getLogger(__name__)


asset_router = APIRouter(prefix="/assets", tags=["assets", "comments"])
comment_router = APIRouter(prefix="/comments", tags=["comments"])
# Mentionable-users picker. Lives next to comment endpoints because
# its only consumer is the @-mention autocomplete — putting it next
# to ``project_members.py`` would couple the member-management surface
# (admin-only) to a ``project.read`` endpoint that exists only to
# power the mention picker.
project_mentionable_router = APIRouter(
    prefix="/projects",
    tags=["projects", "comments", "mentions"],
)


@asset_router.post(
    "/{asset_kind}/{asset_id}/comments",
    response_model=CommentRead,
    status_code=status.HTTP_201_CREATED,
)
def post_asset_comment(
    asset_kind: str,
    asset_id: uuid.UUID,
    body: CommentCreateRequest,
    user: AuthUser = Depends(get_current_user),
) -> CommentRead:
    actor_id = parse_actor(user)
    with get_session() as session:
        canonical_kind, project_id, tenant_id = resolve_asset_for_comment(
            session, asset_kind, asset_id
        )
        # 404-on-no-access matches the rest of the project surface.
        verify_asset_capability(
            session,
            project_id=project_id,
            asset_kind=canonical_kind,
            asset_id=asset_id,
            user=user,
            required_capability="asset.comment.write",
            detail="Asset not found",
        )
        verify_project_irb_active(
            session,
            project_id,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        verify_project_export_controls(
            session,
            project_id,
            user=user,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        try:
            row = post_comment(
                session,
                author_id=actor_id,
                asset_kind=canonical_kind,
                asset_id=asset_id,
                body=body.body,
                tenant_id=tenant_id,
                parent_id=body.parent_id,
            )
        except InvalidCommentError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(exc),
            ) from exc
        # Resolve + notify @mentions inside the same transaction so a
        # commit-time failure rolls back the comment AND the
        # notifications atomically. Self-mentions are filtered at the
        # resolver — author never paged for their own comment.
        recipients = resolve_mentions_to_users(
            session,
            body=row.body,
            project_id=project_id,
            tenant_id=tenant_id,
            exclude_user_id=actor_id,
        )
        recipients = recipients_who_can_read(
            session,
            project_id=project_id,
            asset_kind=canonical_kind,
            asset_id=asset_id,
            recipient_ids=recipients,
        )
        notify_mention_recipients(
            session,
            comment=row,
            recipient_ids=recipients,
        )
        session.commit()
        return CommentRead.model_validate(row)


@asset_router.get(
    "/{asset_kind}/{asset_id}/comments",
    response_model=list[CommentRead],
)
def list_asset_comments_endpoint(
    asset_kind: str,
    asset_id: uuid.UUID,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    user: AuthUser = Depends(get_current_user),
) -> list[CommentRead]:
    with get_session() as session:
        canonical_kind, project_id, _tenant_id = resolve_asset_for_comment(
            session, asset_kind, asset_id
        )
        verify_asset_capability(
            session,
            project_id=project_id,
            asset_kind=canonical_kind,
            asset_id=asset_id,
            user=user,
            required_capability="asset.read.metadata",
            detail="Asset not found",
        )
        verify_project_export_controls(
            session,
            project_id,
            user=user,
            operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
        )
        try:
            rows = list_asset_comments(
                session,
                asset_kind=canonical_kind,
                asset_id=asset_id,
                limit=limit,
                offset=offset,
            )
        except InvalidCommentError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(exc),
            ) from exc
        # Populate reply_count via a single GROUP BY across all
        # top-level parents on the page. Replies (rows with a non-
        # null parent_id) always get 0 — depth-1 cap. Empty
        # ``top_level_ids`` short-circuits the helper to {} so a
        # page of pure replies (rare; only when back-fill prepended
        # zero parents) skips the round-trip entirely.
        top_level_ids = {r.id for r in rows if r.parent_id is None}
        reply_counts = count_replies_by_parent(session, parent_ids=top_level_ids)
        return [
            CommentRead(
                id=r.id,
                asset_kind=r.asset_kind,
                asset_id=r.asset_id,
                author_id=r.author_id,
                body=r.body,
                created_at=r.created_at,
                edited_at=r.edited_at,
                parent_id=r.parent_id,
                reply_count=reply_counts.get(r.id, 0),
            )
            for r in rows
        ]


@comment_router.patch("/{comment_id}", response_model=CommentRead)
def patch_comment(
    comment_id: uuid.UUID,
    body: CommentEditRequest,
    user: AuthUser = Depends(get_current_user),
) -> CommentRead:
    actor_id = parse_actor(user)
    with get_session() as session:
        # Resolve the comment's project FIRST so we can run
        # the project-access gate. The service-layer 404 (not-
        # found) is anti-enumeration-safe: a comment id from
        # an inaccessible project returns the same 404 as a
        # missing comment.
        from backend.models.assets.comments import AssetComment

        existing = session.get(AssetComment, comment_id)
        if existing is None or existing.deleted_at is not None:
            raise HTTPException(status_code=404, detail="comment not found")
        verify_asset_capability(
            session,
            project_id=existing.project_id,
            asset_kind=existing.asset_kind,
            asset_id=existing.asset_id,
            user=user,
            required_capability="asset.comment.write",
            detail="comment not found",
        )
        verify_project_irb_active(
            session,
            existing.project_id,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        verify_project_export_controls(
            session,
            existing.project_id,
            user=user,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        # Token-diff snapshot BEFORE the edit. Pure regex extraction
        # so this costs nothing — no DB. The eventual resolver call
        # below operates only on net-new tokens, so re-mentions of
        # users already paged in a prior post/edit stay silent (same
        # UX as GitHub / Linear / Slack) AND the member-roster query
        # only runs once per edit. Both halves of the diff are
        # evaluated against the SAME member snapshot, eliminating a
        # TOCTOU window on concurrent membership churn.
        prior_tokens = extract_mention_tokens(existing.body or "")
        try:
            row = edit_comment(
                session,
                comment_id=comment_id,
                actor_id=actor_id,
                body=body.body,
            )
        except InvalidCommentError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(exc),
            ) from exc
        except CommentAccessDeniedError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except CommentNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        new_tokens = extract_mention_tokens(row.body)
        net_new_tokens = new_tokens - prior_tokens
        recipients = resolve_tokens_to_users(
            session,
            tokens=net_new_tokens,
            project_id=row.project_id,
            tenant_id=row.tenant_id,
            exclude_user_id=actor_id,
        )
        recipients = recipients_who_can_read(
            session,
            project_id=row.project_id,
            asset_kind=row.asset_kind,
            asset_id=row.asset_id,
            recipient_ids=recipients,
        )
        notify_mention_recipients(
            session,
            comment=row,
            recipient_ids=recipients,
        )
        session.commit()
        return CommentRead.model_validate(row)


@comment_router.delete(
    "/{comment_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
)
def delete_comment_endpoint(
    comment_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> Response:
    actor_id = parse_actor(user)
    with get_session() as session:
        from backend.models.assets.comments import AssetComment

        existing = session.get(AssetComment, comment_id)
        if existing is None or existing.deleted_at is not None:
            raise HTTPException(status_code=404, detail="comment not found")
        verify_asset_capability(
            session,
            project_id=existing.project_id,
            asset_kind=existing.asset_kind,
            asset_id=existing.asset_id,
            user=user,
            required_capability="asset.comment.write",
            detail="comment not found",
        )
        verify_project_irb_active(
            session,
            existing.project_id,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        verify_project_export_controls(
            session,
            existing.project_id,
            user=user,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        try:
            delete_comment(
                session,
                comment_id=comment_id,
                actor_id=actor_id,
                actor_is_admin=user.is_admin,
            )
        except CommentAccessDeniedError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except CommentNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@project_mentionable_router.get(
    "/{project_id}/mentionable-users",
    response_model=list[MentionableUserOut],
)
def list_mentionable_users_endpoint(
    project_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> list[MentionableUserOut]:
    """List the project's @-mentionable users (members + owner).

    Requires ``project.read`` — anyone who can read comments needs to
    be able to know who they can mention. A non-member or non-owner
    caller gets the same 404 the rest of the project surface uses
    (anti-enumeration).

    Tenant scope is derived from the project row, NOT from the
    request actor's contextvar — matches the codebase tenant-binding
    invariant. A project with NULL tenant returns NULL-tenant members
    only; a tenant-bound project returns same-tenant members only.
    """
    with get_session() as session:
        # Verify access first; 404 (anti-enumeration) for non-members.
        verify_project_capability(session, project_id, user, "project.read")
        verify_project_export_controls(
            session,
            project_id,
            user=user,
            operation=ProjectPolicyOperation.ASSET_READ_METADATA,
        )
        # Pull the project's tenant_id for the directory query. The
        # tenant_id is bound to the project, not derived from the
        # caller; see the tenant-binding invariant in AGENTS.md.
        project = session.get(ProjectModel, project_id)
        if project is None:
            # The capability gate above would normally 404 first, but a
            # narrow race with project deletion mid-request can leave
            # us here. Match the same anti-enumeration shape.
            raise HTTPException(status_code=404, detail="project not found")
        rows = list_mentionable_users(
            session,
            project_id=project_id,
            tenant_id=project.tenant_id,
        )
        return [
            MentionableUserOut(
                user_id=r.user_id,
                display_name=r.display_name,
                mention_token=r.mention_token,
            )
            for r in rows
        ]


@project_mentionable_router.get(
    "/{project_id}/comments/counts",
    response_model=list[CommentCountEntry],
)
def list_project_comment_counts(
    project_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> list[CommentCountEntry]:
    """Return per-asset live comment counts for one project.

    Powers the workspace-listing badge UI without an N+1 fetch —
    one round-trip per project view, regardless of how many assets
    are listed. Requires ``asset.read.metadata``; non-members get
    the standard project-surface 404.

    Tenant scope derives from the project row, not the request
    actor (codebase tenant-binding invariant). NULL-tenant project
    returns NULL-tenant counts; tenant-bound project returns same-
    tenant counts. Cross-tenant comments cannot leak through.

    Returns a list (not a dict) so the JSON shape stays stable
    when ``asset_id`` UUIDs would otherwise have to be stringified
    as map keys — the JSON spec only allows string keys, but the
    DTO list lets clients keep the typed UUID round-trip.
    """
    with get_session() as session:
        verify_project_capability(session, project_id, user, "asset.read.metadata")
        verify_project_export_controls(
            session,
            project_id,
            user=user,
            operation=ProjectPolicyOperation.ASSET_READ_METADATA,
        )
        project = session.get(ProjectModel, project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="project not found")
        # Service returns rows pre-sorted by (asset_kind, asset_id)
        # via the SQL ORDER BY — the endpoint just maps to DTOs.
        # Stable client-diff order is part of the contract.
        rows = count_comments_by_asset(
            session,
            project_id=project_id,
            tenant_id=project.tenant_id,
        )
        return [
            CommentCountEntry(asset_kind=kind, asset_id=asset_id, count=count)
            for kind, asset_id, count in rows
        ]


__all__ = ["asset_router", "comment_router", "project_mentionable_router"]
