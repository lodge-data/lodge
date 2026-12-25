"""Search query log — one row per /api/search/assets request.

Backs the admin analytics dashboard (zero-result queries, top
queries, click-through rate when joined with ``search_click_events``).
Writes are fire-and-forget from the endpoint: if the insert
fails the primary search request still succeeds.

Retained by the scheduled retention purge. The retention task deletes rows
older than the configured retention window using ``emitted_at``.

Click-through tracking ships in ``search_click_events``.
Join key: ``(user_id, q)``.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import Index
from sqlmodel import Field, SQLModel

from backend.models.base import TenantMixin, UUIDMixin, utcnow


class SearchQuery(UUIDMixin, TenantMixin, SQLModel, table=True):
    """One logged search — q + filter counts + result count."""

    __tablename__ = "search_queries"
    __table_args__ = (
        # Time-bucketed aggregations (popular this week, zero-
        # result trends) scan by emitted_at; tenant scoping joins
        # the tenant predicate. Compound index matches the reader
        # path from ``search_query_service``.
        Index(
            "ix_search_query_tenant_emitted",
            "tenant_id",
            "emitted_at",
        ),
    )

    user_id: uuid.UUID = Field(foreign_key="users.id", index=True)
    # Truncated to 512 at write time so a pathological 10MB query
    # body can't blow up a row.
    q: str = Field(max_length=512)
    # Number of facet values selected at query time. Useful for
    # "users who filter heavily vs not" segmentation, without
    # preserving the actual filter values (those may contain
    # PII — owner ids, tag labels).
    filter_count: int = Field(default=0)
    results_count: int = Field(default=0)
    latency_ms: Optional[int] = Field(default=None)
    emitted_at: datetime = Field(default_factory=utcnow, index=True)
