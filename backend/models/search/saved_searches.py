"""Server-side saved searches.

The original saved-search surface lived in browser ``localStorage``,
keyed per user. That's fine for a single-device habit but doesn't
let us:

- Sync saved searches across the user's devices.
- Run alerts on a saved search server-side ("notify me when new
  assets match this query"). Alerts need a scheduled task that
  re-runs the query — that task lives in the worker process and
  can only see what's in the database.

This model is the durable store backing those features.

Shape mirrors what ``SavedSearch`` carries in the frontend
(``id`` / ``name`` / ``q`` / ``filters``) so the API → UI mapping
is a 1:1 rename, not a reshape.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import Column
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel, UniqueConstraint

from backend.models.assets.kinds import AssetKind
from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin


class SavedSearch(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    """One persisted saved search per ``(user_id, name)``.

    ``tenant_id`` is provided by ``TenantMixin`` and stays NULL until
    multi-tenant activation, matching the repo-wide convention for
    cross-cutting tables. Activation populates the column from the
    auth context at write time and adds ``WHERE tenant_id = :tenant``
    to the LIST query; single-tenant deployments are unaffected.
    """

    __tablename__ = "saved_searches"
    __table_args__ = (
        UniqueConstraint(
            "user_id",
            "name",
            name="uq_saved_search_name",
        ),
    )

    user_id: uuid.UUID = Field(foreign_key="users.id", index=True)
    name: str = Field(max_length=128)
    # Full-text query string. Empty string is allowed — operators
    # save filter-only "show me everything in project X tagged Y"
    # bookmarks too.
    q: str = Field(default="", max_length=512)
    # Filter object — kinds, project_ids, owner_ids, tags,
    # glossary_terms. JSONB so the schema can evolve without a
    # migration; the SavedSearchPayload pydantic model below
    # re-validates the shape on read + write.
    filters: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )

    # Alert state — set by the scheduler. Default-off:
    # alerts are noisy by nature, so a fresh saved search never
    # starts paging the user. ``last_seen_asset_ids`` is the
    # JSONB list of asset id strings the alert dispatcher has
    # already notified on; the next replay diffs against it to
    # produce the new-hits payload.
    alert_enabled: bool = Field(
        default=False,
        sa_column_kwargs={"nullable": False, "server_default": "false"},
    )
    last_seen_asset_ids: list[str] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False, server_default="[]"),
    )
    last_alert_at: Optional[datetime] = Field(default=None)


class SavedSearchFilters(SQLModel):
    """Validated shape of ``SavedSearch.filters``. Each list
    defaults to empty so a partial JSONB row reads cleanly."""

    kinds: list[AssetKind] = Field(default_factory=list)
    project_ids: list[uuid.UUID] = Field(default_factory=list)
    owner_ids: list[uuid.UUID] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    glossary_terms: list[str] = Field(default_factory=list)
    quality_statuses: list[str] = Field(default_factory=list)
    include_archived: bool = False


class SavedSearchCreate(SQLModel):
    """Body for ``POST /api/saved-searches``."""

    name: str = Field(min_length=1, max_length=128)
    q: str = Field(default="", max_length=512)
    filters: Optional[SavedSearchFilters] = None


class SavedSearchUpdate(SQLModel):
    """Body for ``PATCH /api/saved-searches/{id}``. All fields
    optional; absent = leave alone. ``alert_enabled`` flips the
    scheduler-side toggle; turning it ON does NOT immediately
    fire alerts for existing matches — the first dispatch tick
    after the flip seeds ``last_seen_asset_ids`` with the current
    result set + alerts only on subsequent new hits, so the user
    isn't paged on the contents of the saved search at the moment
    they enabled alerts."""

    name: Optional[str] = Field(default=None, min_length=1, max_length=128)
    q: Optional[str] = Field(default=None, max_length=512)
    filters: Optional[SavedSearchFilters] = None
    alert_enabled: Optional[bool] = None


class SavedSearchRead(SQLModel):
    """Response shape — opaque ``id`` so the frontend can use it
    as a stable key for re-render keys + the alerts-side row
    pointer."""

    model_config = {"from_attributes": True}

    id: uuid.UUID
    name: str
    q: str
    filters: dict[str, Any]
    alert_enabled: bool
    last_alert_at: Optional[datetime]
    created_at: datetime
    updated_at: datetime
