"""Cross-tenant data sharing agreements.

A tenant can explicitly grant another tenant read access to one
of its assets. The grant is per-asset (polymorphic via
``asset_kind`` + ``asset_id``) so an owner can share a single
dataset without exposing every asset in their tenant. Serves the
"federated reference dataset" use case: an
institutional tenant publishes a curated reference table and
multiple peer tenants read it without copying.

**Read-path integration is handled separately**: the model
+ admin plumbing + audit live here. Wiring the
:func:`can_read_via_share` check into individual asset read
endpoints is a per-endpoint follow-on (it touches ~15 surfaces).
The shape is stable so the check can be added later without refactoring.

**Soft-revoke vs hard-delete**: ``revoked_at`` is a timestamp
column. Revoke stamps it, delete removes the row. Soft-revoke
preserves the audit trail of when access was withdrawn for
compliance / investigation; hard-delete is admin-only cleanup
for typo'd grants that never landed in production.

**FK cascade**: ``tenant_owner_id`` and ``tenant_recipient_id``
both ``ON DELETE CASCADE`` on ``tenants.id`` so a tenant purge
sweeps every agreement either side of it. There's no
operational meaning in keeping a share row when one of its
tenants no longer exists.

The ``asset_id`` column carries no FK because asset_id can
target any of the 13 asset-kind tables (polymorphic). Lifecycle
is enforced by the application layer:
:func:`backend.modules.tenants.shares.revoke_share_for_deleted_asset`
runs on asset delete to revoke the agreement before the asset
row is gone.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import Column, ForeignKey, Index, text
from sqlmodel import Field, SQLModel

from backend.models.base import TimestampMixin, UUIDMixin


class TenantShareAgreement(UUIDMixin, TimestampMixin, SQLModel, table=True):
    """One row per asset granted from owner-tenant to recipient-tenant.

    The same (owner, recipient, asset) combo can have multiple
    rows IF earlier ones are revoked — the unique constraint is
    partial-on-not-revoked. This lets an admin grant → revoke →
    re-grant without conflict, while preventing two simultaneous
    live grants for the same asset.
    """

    __tablename__ = "tenant_share_agreements"
    __branch_main_only__ = True
    __table_args__ = (
        # Partial unique: only ONE live grant per (owner, recipient,
        # kind, id) at a time. Revoked rows stay for audit but the
        # identifier slot is free for re-grant.
        Index(
            "uq_tenant_share_active",
            "tenant_owner_id",
            "tenant_recipient_id",
            "asset_kind",
            "asset_id",
            unique=True,
            postgresql_where=text("revoked_at IS NULL"),
        ),
        # Per-recipient lookup hot path: "what shares does tenant B
        # currently have access to?" — runs on every read.
        Index(
            "ix_tenant_share_recipient_active",
            "tenant_recipient_id",
            "asset_kind",
            "asset_id",
            postgresql_where=text("revoked_at IS NULL"),
        ),
    )

    tenant_owner_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("tenants.id", ondelete="CASCADE"),
            nullable=False,
        ),
    )
    tenant_recipient_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("tenants.id", ondelete="CASCADE"),
            nullable=False,
        ),
    )

    # Polymorphic asset reference. ``asset_kind`` is the AssetKind
    # enum value (string) — not FK'd to a kind registry table
    # because the registry is in code. ``asset_id`` is
    # FK-less for the same reason it's FK-less elsewhere in the
    # polymorphic stack: each kind lives in its own table.
    asset_kind: str = Field(max_length=64, sa_column_kwargs={"nullable": False})
    asset_id: uuid.UUID = Field(sa_column_kwargs={"nullable": False})

    granted_by_user_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )

    # Revocation. NULL = active. Stamping ``revoked_at`` releases
    # the active partial-unique slot for re-grant; the row stays
    # for audit.
    revoked_at: Optional[datetime] = Field(default=None)
    # Track who revoked, for the same compliance-audit reason as
    # granted_by_user_id. SET NULL on user delete.
    revoked_by_user_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )


__all__ = ["TenantShareAgreement"]
