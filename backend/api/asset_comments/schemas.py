"""Asset comment API DTOs."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field


class CommentCreateRequest(BaseModel):
    body: str = Field(min_length=1, max_length=16 * 1024)
    # Optional reply target. ``null`` (default) creates a top-level
    # comment. The service validates that the parent exists, lives on
    # the same asset, and is itself a top-level comment (depth-1
    # threading) — see ``post_comment`` in
    # :mod:`backend.modules.comments.service`.
    parent_id: Optional[uuid.UUID] = None


class CommentEditRequest(BaseModel):
    body: str = Field(min_length=1, max_length=16 * 1024)


class CommentRead(BaseModel):
    """Public representation of a comment row.

    ``deleted_at`` is intentionally NOT surfaced — soft-deleted
    rows are filtered at the SQL boundary (see
    ``list_asset_comments``) so a successful response always
    represents a live row. Moderation surfaces that expose deletion
    state must use a dedicated DTO instead of widening this public
    viewer model.

    ``parent_id`` is ``None`` for top-level comments and the
    parent's id for replies. Clients group by parent_id to render
    a thread tree; the list endpoint returns a flat
    chronologically-ordered slice, matching how Slack / Linear /
    Discord ship the same data.

    ``reply_count`` is populated only on the LIST endpoint and is
    always ``0`` on POST / PATCH responses (the writer just got
    back the row they posted/edited; a count would be a stale
    snapshot anyway). For replies (rows with a non-null
    ``parent_id``) it's always 0 — the depth-1 cap means a reply
    can never have replies of its own. The list endpoint computes
    counts via a single GROUP BY across all top-level parents on
    the page so the badge UI doesn't have to fan out.
    """

    model_config = {"from_attributes": True}

    id: uuid.UUID
    asset_kind: str
    asset_id: uuid.UUID
    author_id: uuid.UUID
    body: str
    created_at: datetime
    edited_at: Optional[datetime]
    parent_id: Optional[uuid.UUID] = None
    reply_count: int = 0


class MentionableUserOut(BaseModel):
    """One row in the @-mention autocomplete picker.

    ``mention_token`` is ``None`` when the user's email local-part
    collides with another active project member's local-part — the
    UI should render the row but disable insertion for it (matching
    the resolver's silent-drop on ambiguous tokens).

    Email intentionally NOT exposed at this viewer-level surface —
    the project's compliance posture (HIPAA / FERPA / ITAR) makes
    avoidable PII surfaces a posture cost we don't pay. Admin-level
    consumers who need email can read the project_members admin API.
    """

    user_id: uuid.UUID
    display_name: str
    mention_token: Optional[str]


class CommentCountEntry(BaseModel):
    """One row in the project comment-counts response.

    The frontend uses ``(asset_kind, asset_id)`` to key the
    workspace-listing badge; ``count`` is the live (non-soft-
    deleted) comment count INCLUDING replies — a 5-message thread
    reads "5 comments". The UI can render thread-shape detail
    (e.g. "1 + 4 replies") if it ever cares; the count itself is
    the badge primitive.
    """

    asset_kind: str
    asset_id: uuid.UUID
    count: int
