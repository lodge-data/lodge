"""Per-asset-kind data retention policies.

A retention policy says: "rows of this kind older than N days, not
already archived, should be auto-archived on the next scheduled
tick." Archiving is reversible via the existing Archive UI — the
policy sets ``archived_at``, not ``deleted_at``, so no data is
lost without operator action.

Hard-delete of archived rows stays behind the existing
admin-triggered ``/admin/retention/purge`` endpoint. This model adds
the softer "age out of active view" step that most compliance
regimes ask for: "show that old inactive data is not visible in
day-to-day UI."

Constraints:
- One policy per ``(tenant_id, asset_kind)`` tuple. A kind can be
  covered by at most one active rule; operators disable a policy
  rather than juggle overlapping rules.
- ``archive_after_days`` >= 1 (0 would instantly archive every row
  on first tick — almost certainly a misconfig; blocked at the
  write boundary).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import UniqueConstraint
from sqlmodel import Field, SQLModel

from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin


class RetentionPolicy(
    UUIDMixin,
    TenantMixin,
    TimestampMixin,
    SQLModel,
    table=True,
):
    """One retention rule."""

    __tablename__ = "retention_policies"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "asset_kind",
            name="uq_retention_policies_tenant_kind",
            postgresql_nulls_not_distinct=True,
        ),
    )

    asset_kind: str = Field(max_length=64, index=True)
    archive_after_days: int = Field(ge=1)
    enabled: bool = Field(default=True)
    description: Optional[str] = Field(default=None, max_length=512)
    created_by: uuid.UUID = Field(nullable=False)
    # Stamped by the scheduled task on every successful apply so
    # operators can see the policy is actively firing. NULL on
    # rows that have never run (policy created but scheduler
    # hasn't ticked yet OR the kind has no matching rows to
    # archive).
    last_applied_at: Optional[datetime] = Field(default=None)
    last_archived_count: int = Field(default=0)
