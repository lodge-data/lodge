"""Query helpers for the DomainEvent-backed activity feed.

Three filter axes (all optional, freely combinable):

- ``project_id``: restrict to events on one project
- ``asset_kind`` + ``asset_id``: restrict to events on one asset
- ``actor_id``: restrict to events driven by one user

Pagination uses a ``(emitted_at, id)`` cursor so tied-timestamp rows
tiebreak deterministically. The cursor is opaque to callers —
emit it straight back from the response.
"""

from __future__ import annotations

import base64
import json
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Optional

import sqlalchemy as sa
from pydantic import BaseModel
from sqlmodel import Session, col, select

from backend.models.access.users import User
from backend.models.events.domain_events import DomainEvent


@dataclass(frozen=True)
class ActivityCursor:
    emitted_at: datetime
    id: uuid.UUID

    @classmethod
    def decode(cls, raw: Optional[str]) -> Optional["ActivityCursor"]:
        if not raw:
            return None
        try:
            data = json.loads(base64.urlsafe_b64decode(raw.encode("ascii")))
            return cls(
                emitted_at=datetime.fromisoformat(data["t"]),
                id=uuid.UUID(data["i"]),
            )
        except (ValueError, KeyError, TypeError, json.JSONDecodeError):
            # An opaque cursor the client tampered with isn't an error —
            # just reset to "start from the top" so the feed degrades
            # gracefully instead of 500-ing.
            return None

    def encode(self) -> str:
        payload = json.dumps({"t": self.emitted_at.isoformat(), "i": str(self.id)})
        return base64.urlsafe_b64encode(payload.encode("ascii")).decode("ascii")


class ActivityEntry(BaseModel):
    """A single row as the API consumer sees it. Field names mirror
    ``DomainEvent`` verbatim so the payload schema is reusable across
    consumers (feed UI, webhook dispatcher, search indexer).

    ``actor_display_name`` is hydrated server-side via a LEFT JOIN
    onto ``users`` so the feed UI doesn't have to do an N+1
    per-row lookup. Email is intentionally NOT exposed — display_name
    is already shown on members lists and asset detail pages, so
    surfacing it here is consistent. The OUTER JOIN is defensive
    against any future schema migration that could leave a
    DomainEvent referencing a deleted user row; today the FK is
    NO ACTION, so a missing-user state can't actually arise. ``None``
    means the event had no actor (system events / scheduler ticks).
    """

    model_config = {"from_attributes": True}

    id: uuid.UUID
    verb: str
    actor_id: Optional[uuid.UUID]
    actor_display_name: Optional[str] = None
    project_id: Optional[uuid.UUID]
    asset_kind: Optional[str]
    asset_id: Optional[uuid.UUID]
    payload: dict
    emitted_at: datetime


class ActivityPage(BaseModel):
    entries: list[ActivityEntry]
    # Opaque — pass back as ``cursor`` on the next request.
    # ``None`` means "end of feed, nothing more to load".
    next_cursor: Optional[str]


def visible_asset_reference(kind_column: Any, id_column: Any) -> sa.ColumnElement[bool]:
    """True when a row's ``(kind, id)`` asset reference may be shown.

    A row that names a registered asset is visible only while that asset is
    readable through the governed reference view, so row-level security on
    the asset decides. A hidden asset and a deleted one look the same. Rows
    with no asset, or naming something other than an asset, are unaffected.
    """
    from backend.modules.assets.registry import all_kinds

    asset_kinds = sorted(module.kind.value for module in all_kinds())
    reference = sa.table("lodge_visible_asset_references", sa.column("kind"), sa.column("id"))
    readable = (
        sa.select(sa.literal(True))
        .select_from(reference)
        .where(reference.c.kind == kind_column, reference.c.id == id_column)
        .limit(1)
        .scalar_subquery()
    )
    return sa.or_(
        id_column.is_(None),
        kind_column.is_(None),
        kind_column.not_in(asset_kinds),
        readable.is_(True),
    )


def list_activity(
    session: Session,
    *,
    project_id: Optional[uuid.UUID] = None,
    asset_kind: Optional[str] = None,
    asset_id: Optional[uuid.UUID] = None,
    actor_id: Optional[uuid.UUID] = None,
    limit: int = 50,
    cursor: Optional[str] = None,
    exclude_verb_prefixes: tuple[str, ...] = (),
) -> ActivityPage:
    """Return the next page of activity matching the filters.

    ``limit`` is clamped to ``[1, 200]`` so a single expensive caller
    can't paginate the whole world in one request. An event about an asset
    the session cannot read is omitted, in the query so it cannot starve
    a page.
    """
    safe_limit = max(1, min(limit, 200))
    # LEFT OUTER JOIN onto users so events with NULL actor_id (system
    # events, FK-cascaded user deletes) still surface — the join just
    # leaves display_name=None on those rows. One round-trip vs N+1
    # if the API hydrated actor names per-row in Python.
    stmt = select(DomainEvent, User.display_name).outerjoin(
        User,
        User.id == DomainEvent.actor_id,  # type: ignore[arg-type]
    )

    # Owner-only verbs (saved_search.alert) MUST NOT surface in any
    # shared activity feed: the saved-search owner already gets a
    # direct notification, and the payload includes
    # the user's raw query + the full new-hit list. Surfacing it in
    # the project / asset activity feed would leak both to every
    # other project viewer.
    from backend.modules.notifications.dispatch import OWNER_ONLY_VERBS

    if OWNER_ONLY_VERBS:
        stmt = stmt.where(~col(DomainEvent.verb).in_(OWNER_ONLY_VERBS))
    # In-query so the exclusion cannot starve a page: dropping rows after
    # the LIMIT would let a burst of excluded verbs crowd real events out
    # of the fetched window entirely.
    for prefix in exclude_verb_prefixes:
        stmt = stmt.where(~col(DomainEvent.verb).like(f"{prefix}%"))
    stmt = stmt.where(
        visible_asset_reference(col(DomainEvent.asset_kind), col(DomainEvent.asset_id))
    )
    if project_id is not None:
        stmt = stmt.where(DomainEvent.project_id == project_id)
    if asset_kind is not None:
        stmt = stmt.where(DomainEvent.asset_kind == asset_kind)
    if asset_id is not None:
        stmt = stmt.where(DomainEvent.asset_id == asset_id)
    if actor_id is not None:
        stmt = stmt.where(DomainEvent.actor_id == actor_id)

    parsed = ActivityCursor.decode(cursor)
    if parsed is not None:
        # Keyset pagination on the DESC-ordered stream: the next page
        # starts at the row strictly older than the cursor. Tuple
        # compare lets Postgres use the composite index
        # (emitted_at DESC, id DESC) efficiently.
        from sqlalchemy import tuple_

        stmt = stmt.where(
            tuple_(DomainEvent.emitted_at, DomainEvent.id) < tuple_(parsed.emitted_at, parsed.id)
        )

    # Over-fetch one row to tell whether another page exists without
    # a separate count query.
    stmt = stmt.order_by(col(DomainEvent.emitted_at).desc(), col(DomainEvent.id).desc()).limit(
        safe_limit + 1
    )

    pairs = list(session.execute(stmt).all())
    has_more = len(pairs) > safe_limit
    pairs = pairs[:safe_limit]

    entries = [
        ActivityEntry(
            id=ev.id,
            verb=ev.verb,
            actor_id=ev.actor_id,
            actor_display_name=display_name,
            project_id=ev.project_id,
            asset_kind=ev.asset_kind,
            asset_id=ev.asset_id,
            payload=ev.payload,
            emitted_at=ev.emitted_at,
        )
        for ev, display_name in pairs
    ]
    next_cursor: Optional[str] = None
    if has_more and pairs:
        last_ev = pairs[-1][0]
        next_cursor = ActivityCursor(emitted_at=last_ev.emitted_at, id=last_ev.id).encode()

    return ActivityPage(entries=entries, next_cursor=next_cursor)
