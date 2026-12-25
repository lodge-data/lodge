"""Search click-through log — one row per result the user clicked.

Deferred sibling of :class:`SearchQuery` — when a user runs a
search and then clicks a result, the frontend POSTs one row
here. Joins back to ``search_queries`` by ``(user_id, q)`` at
aggregation time so admin analytics can compute per-query CTR
(click-through rate) without a hard FK.

Retained by the scheduled retention purge alongside ``search_queries``.
No PII beyond what's already in ``search_queries`` (the asset kind + id
are visible to the clicking user by definition; they just clicked them).
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import Index
from sqlmodel import Field, SQLModel

from backend.models.base import TenantMixin, UUIDMixin, utcnow


class SearchClickEvent(UUIDMixin, TenantMixin, SQLModel, table=True):
    """One click from a search result list."""

    __tablename__ = "search_click_events"
    __table_args__ = (
        # Mirrors ``search_queries`` compound index so admin
        # dashboards can time-bucket clicks the same way they
        # time-bucket queries.
        Index(
            "ix_search_click_tenant_emitted",
            "tenant_id",
            "emitted_at",
        ),
        # ``(user_id, q)`` is the join key for per-query CTR;
        # index both sides so the aggregation GROUP BYs are
        # cheap at any scale.
        Index(
            "ix_search_click_user_q",
            "user_id",
            "q",
        ),
    )

    user_id: uuid.UUID = Field(foreign_key="users.id", index=True)
    # Same 512-char truncation as SearchQuery so the join key
    # matches byte-for-byte.
    q: str = Field(max_length=512)
    # Asset the user clicked. ``clicked_kind`` is validated against
    # ``AssetKind`` at the endpoint layer; the column stays a
    # plain string so historical kinds remain readable if the
    # enum evolves.
    clicked_kind: str = Field(max_length=64)
    clicked_id: uuid.UUID = Field()
    # 1-indexed rank in the search result list at click time.
    # Capped at 10_000 at the endpoint so a pathological value
    # can't skew analytics.
    clicked_rank: int = Field(default=1)
    emitted_at: datetime = Field(default_factory=utcnow, index=True)
