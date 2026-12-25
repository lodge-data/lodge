"""Per-asset comment service.

Comments support one reply level through ``parent_id``. Nested reply
chains are intentionally rejected to keep rendering and digest queries
bounded.

Access model:
  - Read: any user with project access can read non-deleted
    comments. Soft-deleted comments are filtered out at the
    list boundary; their bodies are never surfaced.
  - Write: any user with project access can post a comment
    authored by themselves.
  - Edit: ONLY the original author. Edits stamp ``edited_at``
    so the UI can render an "edited" indicator.
  - Soft-delete: author OR an admin. Hard delete is not exposed
    via the API, preserving audit history and reply integrity.

The service helpers do NOT perform project-access checks
themselves — those happen at the endpoint boundary via
``verify_project_access``. The service is the dumb persistence
layer; the endpoint owns authorization. This matches the
pattern in ``backend.modules.tenants.themes`` /
``backend.modules.bookmarks`` etc.

Branch scope:
  A comment belongs to the person who wrote it, not to whichever project
  branch happened to be checked out when they wrote it. Only the author may
  edit one; only the author or an admin may delete one. So comments are
  written on the Main plane through
  ``main_branch_scope_for_person_owned_row`` -- the same treatment
  conversations, messages and notifications get. A copy-on-write comment
  would be the defect that rule exists to prevent: the thread under an asset
  would fork per branch, a reply would vanish when the author switched
  branches, and merging would duplicate the conversation.

Body:
  - Plain text (Markdown is the frontend's responsibility).
  - 16 KiB cap to bound the row size + protect against
    pathological paste from a runaway editor.
  - No control-char strip — author-controlled, React auto-
    escapes on render. Any non-React renderer must sanitize before
    output.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Optional

from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import main_branch_scope_for_person_owned_row
from backend.models.assets.comments import AssetComment
from backend.modules.assets.registry import AssetKind, model_for
from backend.modules.ontology.entity_survivors import fold_targets, ids_answering_for

logger = logging.getLogger(__name__)


_MAX_BODY_BYTES = 16 * 1024  # 16 KiB
_MAX_LIST_LIMIT = 200


class InvalidCommentError(ValueError):
    """Raised when comment inputs fail validation: bad
    asset_kind, missing asset, empty body, oversized body.
    Endpoint maps to 422."""


class CommentNotFoundError(LookupError):
    """Raised when an edit/delete targets a row that doesn't
    exist OR is already soft-deleted (already-deleted treated
    as "missing" so a re-delete request gets the same response
    as a typo). Endpoint maps to 404."""


class CommentAccessDeniedError(PermissionError):
    """Raised when the caller is authenticated but not permitted
    to edit / delete the comment (edit by non-author, delete by
    non-author non-admin). Endpoint maps to 403."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _validate_asset_kind(asset_kind: str) -> str:
    try:
        return AssetKind(asset_kind).value
    except ValueError as exc:
        raise InvalidCommentError(f"asset_kind {asset_kind!r} is not a known AssetKind") from exc


def _validate_body(body: str) -> str:
    if not isinstance(body, str):
        raise InvalidCommentError(f"body must be a string; got {type(body).__name__}")
    cleaned = body.strip()
    if not cleaned:
        raise InvalidCommentError("body must not be empty")
    if len(cleaned.encode("utf-8")) > _MAX_BODY_BYTES:
        raise InvalidCommentError(f"body exceeds {_MAX_BODY_BYTES} bytes UTF-8")
    return cleaned


def _resolve_project_id(session: Session, asset_kind: str, asset_id: uuid.UUID) -> uuid.UUID:
    """Resolve ``project_id`` from the asset row. Asset MUST
    exist + carry a ``project_id`` column — every kind in the
    registry today is project-scoped. Raises
    :class:`InvalidCommentError` when the asset is missing."""
    model = model_for(asset_kind)
    asset = session.get(model, asset_id)
    if asset is None:
        raise InvalidCommentError(f"asset {asset_kind}:{asset_id} not found")
    project_id = getattr(asset, "project_id", None)
    if not isinstance(project_id, uuid.UUID):
        # Should never happen — every AssetKind today is
        # project-scoped — but defend against a future kind that
        # isn't (e.g. tenant-wide assets).
        raise InvalidCommentError(
            f"asset {asset_kind}:{asset_id} has no project_id; not commentable"
        )
    return project_id


def post_comment(
    session: Session,
    *,
    author_id: uuid.UUID,
    asset_kind: str,
    asset_id: uuid.UUID,
    body: str,
    tenant_id: Optional[uuid.UUID] = None,
    parent_id: Optional[uuid.UUID] = None,
) -> AssetComment:
    """Create a new comment row. Resolves ``project_id`` from
    the asset at write time so the per-project digest doesn't
    have to traverse the asset table later.

    ``parent_id`` is optional. When provided, the parent MUST:
      * exist + not be soft-deleted,
      * be on the SAME ``(asset_kind, asset_id)`` (no cross-asset
        replies — defense against URL-shaped attacks where the
        client posts to asset A but threads under a parent on B),
      * itself have ``parent_id=None`` (depth-1 cap; no nested
        replies). Slack / Linear UX precedent — preserves a flat
        thread tree which is much cheaper to render than an
        unbounded recursion tree.
    Any of those conditions failing raises
    :class:`InvalidCommentError` mapping to 422.
    """
    canonical_kind = _validate_asset_kind(asset_kind)
    canonical_body = _validate_body(body)
    project_id = _resolve_project_id(session, canonical_kind, asset_id)
    if parent_id is not None:
        # Tenant-scoped lookup, NOT a bare ``session.get`` — a bare get
        # would otherwise let an attacker probe parent_id existence
        # across tenants by observing the difference between the
        # "parent not found" and "different asset" 422 messages. With
        # the tenant filter, a cross-tenant uuid resolves to None
        # before the asset-mismatch check runs, so the response shape
        # is identical to a typo'd uuid.
        parent_stmt = select(AssetComment).where(AssetComment.id == parent_id)
        if tenant_id is None:
            parent_stmt = parent_stmt.where(col(AssetComment.tenant_id).is_(None))
        else:
            parent_stmt = parent_stmt.where(AssetComment.tenant_id == tenant_id)
        parent = session.scalar(parent_stmt)
        if parent is None or parent.deleted_at is not None:
            # Treat soft-deleted parent as missing — a reply to a
            # tombstoned thread doesn't make sense and the row would
            # show up as an orphaned reply once the parent is hidden
            # from the list query.
            raise InvalidCommentError(f"parent comment {parent_id} not found")
        if parent.asset_kind != canonical_kind or parent.asset_id != asset_id:
            raise InvalidCommentError(f"parent comment {parent_id} belongs to a different asset")
        if parent.parent_id is not None:
            raise InvalidCommentError(
                "comment threading is single-level; replies cannot themselves be replied to"
            )
    row = AssetComment(
        id=uuid.uuid4(),
        tenant_id=tenant_id,
        project_id=project_id,
        asset_kind=canonical_kind,
        asset_id=asset_id,
        author_id=author_id,
        body=canonical_body,
        parent_id=parent_id,
    )
    with main_branch_scope_for_person_owned_row():
        session.add(row)
        session.flush()
    return row


def edit_comment(
    session: Session,
    *,
    comment_id: uuid.UUID,
    actor_id: uuid.UUID,
    body: str,
) -> AssetComment:
    """Replace the body of an existing comment. Only the
    original author can edit — non-authors get 403; a soft-
    deleted comment is treated as missing (404) regardless of
    actor."""
    canonical_body = _validate_body(body)
    row = session.get(AssetComment, comment_id)
    if row is None or row.deleted_at is not None:
        raise CommentNotFoundError(f"comment {comment_id} not found")
    if row.author_id != actor_id:
        # Only the author can edit. Admins can SOFT-DELETE but
        # not modify the words — preserves authorship integrity.
        raise CommentAccessDeniedError("only the comment author can edit")
    row.body = canonical_body
    row.edited_at = _now()
    with main_branch_scope_for_person_owned_row():
        session.add(row)
        session.flush()
    return row


def delete_comment(
    session: Session,
    *,
    comment_id: uuid.UUID,
    actor_id: uuid.UUID,
    actor_is_admin: bool,
) -> AssetComment:
    """Soft-delete a comment (stamp ``deleted_at``). Author
    OR admin can delete; everyone else gets 403. Already-deleted
    is a 404 — re-delete is intentionally not idempotent so the
    caller knows the action was a no-op."""
    row = session.get(AssetComment, comment_id)
    if row is None or row.deleted_at is not None:
        raise CommentNotFoundError(f"comment {comment_id} not found")
    if row.author_id != actor_id and not actor_is_admin:
        raise CommentAccessDeniedError("only the comment author or an admin can delete")
    row.deleted_at = _now()
    with main_branch_scope_for_person_owned_row():
        session.add(row)
        session.flush()
    return row


def list_asset_comments(
    session: Session,
    *,
    asset_kind: str,
    asset_id: uuid.UUID,
    limit: int = 50,
    offset: int = 0,
) -> list[AssetComment]:
    """Return non-soft-deleted comments for an asset, oldest
    first (chronological thread order).

    Soft-deleted rows are excluded at the SQL boundary. Any moderation
    surface that renders deleted-by-author rows must use a separate
    helper returning a non-tracked DTO (a Pydantic model or dict);
    mutating the ORM row's body to a placeholder is unsafe because any
    subsequent flush in the same session would persist the placeholder
    over the real body.

    Threading-aware pagination: when the paged slice contains a
    reply whose parent lives on an EARLIER page, the parent is
    additionally hydrated and prepended (still chronologically
    ordered). Without this back-fill the client receives orphaned
    replies it can't render — it has no parent row to anchor the
    thread header. Soft-deleted parents stay hidden (the orphan
    case is intentional).

    For an entity, the thread also carries comments stored on the
    duplicates merged into it (``ids_answering_for``); a restricted
    duplicate's comments stay off an open survivor.

    Caller MUST verify project access BEFORE calling this — the
    service trusts that gate happened at the endpoint."""
    canonical_kind = _validate_asset_kind(asset_kind)
    asset_ids = (
        ids_answering_for(session, entity_id=asset_id)
        if canonical_kind == AssetKind.ENTITY.value
        else [asset_id]
    )
    if limit < 1:
        limit = 1
    if limit > _MAX_LIST_LIMIT:
        limit = _MAX_LIST_LIMIT
    if offset < 0:
        offset = 0
    stmt = (
        select(AssetComment)
        .where(col(AssetComment.asset_kind) == canonical_kind)
        .where(col(AssetComment.asset_id).in_(asset_ids))
        .where(col(AssetComment.deleted_at).is_(None))
        .order_by(col(AssetComment.created_at).asc())
        .limit(limit)
        .offset(offset)
    )
    page = list(session.scalars(stmt))
    if not page:
        return page
    page_ids = {row.id for row in page}
    missing_parent_ids = {
        row.parent_id for row in page if row.parent_id is not None and row.parent_id not in page_ids
    }
    if not missing_parent_ids:
        return page
    # Back-fill the missing parents. Re-apply the deleted_at filter
    # so an orphaned reply (parent soft-deleted) stays orphaned —
    # we do NOT resurrect tombstones into the response.
    parents_stmt = (
        select(AssetComment)
        .where(col(AssetComment.id).in_(missing_parent_ids))
        .where(col(AssetComment.deleted_at).is_(None))
    )
    parents = list(session.scalars(parents_stmt))
    if not parents:
        return page
    # Merge into a single chronologically-ordered list. Parents that
    # land on a previous page will sort BEFORE the page's first row;
    # this keeps "oldest first" intact for the unified slice.
    merged = parents + page
    merged.sort(key=lambda r: (r.created_at, str(r.id)))
    return merged


def count_comments_by_asset(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: Optional[uuid.UUID] = None,
) -> list[tuple[str, uuid.UUID, int]]:
    """Per-(asset_kind, asset_id) live comment counts for one project.

    Powers the workspace-listing badge (e.g. "23 comments" next to
    an asset). Soft-deleted rows excluded — the count tracks what a
    user would see if they opened the thread today, not the all-
    time total. Replies count alongside top-level (a 5-message
    thread reads "5 comments" — Slack/Linear precedent; the UI
    can render "1 + 4" if it cares about thread shape).

    Returns a list of ``(asset_kind, asset_id, count)`` tuples
    pre-sorted by ``(asset_kind, asset_id)``. The SQL ORDER BY
    pushes the sort into Postgres so the caller pays no Python-
    side cost (the asset count per project is small in practice
    but the deterministic order is the contract — paginated
    client diffs depend on it).

    Tenant scope: child rows derive ``tenant_id`` from the asset
    at write time, so a comment in a NULL-tenant project always
    has ``tenant_id=NULL``, and a comment in a tenant-bound
    project always has ``tenant_id=<that_tenant>``. The filter
    enforces the same invariant at read. Before tenant backfill every row
    is NULL-tenant; afterward, projects that get promoted to
    a tenant will need their existing comment rows re-stamped
    via a data migration — until that migration runs, this query
    will return zero counts for those rows. That is a deliberate
    fail-loud signal (operator sees "0 comments" on assets they
    know have comments), preferable to a silently-cross-tenant-
    visible aggregate.

    Entity comments stored on a merged-away duplicate are counted on its
    survivor (``fold_targets``), matching the thread ``list_asset_comments``
    shows; a duplicate with no foldable survivor keeps its own row.

    Caller MUST verify project access BEFORE calling this."""
    from sqlalchemy import func
    from sqlalchemy import select as sa_select

    stmt = (
        sa_select(
            AssetComment.asset_kind,
            AssetComment.asset_id,
            func.count().label("count"),
        )
        .where(AssetComment.project_id == project_id)
        .where(col(AssetComment.deleted_at).is_(None))
        .group_by(AssetComment.asset_kind, AssetComment.asset_id)
        .order_by(AssetComment.asset_kind, AssetComment.asset_id)
    )
    if tenant_id is None:
        stmt = stmt.where(col(AssetComment.tenant_id).is_(None))
    else:
        stmt = stmt.where(AssetComment.tenant_id == tenant_id)
    rows = [(kind, asset_id, int(count)) for kind, asset_id, count in session.execute(stmt).all()]
    entity_ids = [asset_id for kind, asset_id, _ in rows if kind == AssetKind.ENTITY.value]
    if not entity_ids:
        return rows
    target = fold_targets(session, project_id=project_id, entity_ids=entity_ids)
    folded: dict[tuple[str, uuid.UUID], int] = {}
    for kind, asset_id, count in rows:
        key = (kind, target.get(asset_id, asset_id) if kind == AssetKind.ENTITY.value else asset_id)
        folded[key] = folded.get(key, 0) + count
    return [
        (kind, asset_id, count)
        for (kind, asset_id), count in sorted(
            folded.items(), key=lambda item: (item[0][0], str(item[0][1]))
        )
    ]


def count_replies_by_parent(
    session: Session,
    *,
    parent_ids: set[uuid.UUID],
) -> dict[uuid.UUID, int]:
    """Live (non-soft-deleted) reply counts grouped by parent_id.

    Powers the inline "5 replies" badge on a top-level comment row
    without requiring the client to fetch the full thread. Single
    GROUP BY query — O(replies in the listed parents). Empty input
    short-circuits to ``{}`` with zero DB load.

    Soft-deleted replies are excluded so the count matches what a
    list call would surface today. Tenant scope is implicit: all
    parent_ids in the input set should belong to the same tenant
    scope (the caller's responsibility — typically they're all on
    the same asset row whose tenant_id was already validated).

    Caller MUST verify project access BEFORE calling this — the
    helper is just a counter, not an authorization boundary."""
    if not parent_ids:
        return {}
    from sqlalchemy import func
    from sqlalchemy import select as sa_select

    stmt = (
        sa_select(AssetComment.parent_id, func.count().label("count"))
        .where(col(AssetComment.parent_id).in_(parent_ids))
        .where(col(AssetComment.deleted_at).is_(None))
        .group_by(AssetComment.parent_id)
    )
    out: dict[uuid.UUID, int] = {}
    for parent_id, count in session.execute(stmt).all():
        if parent_id is None:
            # Defensive: GROUP BY on a non-NULL filter should not
            # produce NULL rows; keep the output map strictly keyed.
            continue
        out[parent_id] = int(count)
    return out


__all__ = [
    "CommentAccessDeniedError",
    "CommentNotFoundError",
    "InvalidCommentError",
    "count_comments_by_asset",
    "count_replies_by_parent",
    "delete_comment",
    "edit_comment",
    "list_asset_comments",
    "post_comment",
]
