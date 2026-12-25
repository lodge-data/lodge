"""tenant model + provisioning

Revision ID: 0095
Revises: 0094
Create Date: 2026-04-27 14:45:00.000000

First persisted tenant identity. Nullable ``tenant_id`` columns
already exist on every asset table; this migration ships the
``tenants`` row those columns reference. Tenant-scoped middleware
and FK backfill activate in a later migration — until then,
tenant rows exist but no other table is constrained to them.

Schema:

- ``id`` UUID PK.
- ``name`` operator-facing tenant name (display in admin
  surfaces). Unique only within the active set: a soft-deleted
  tenant's name should be reusable.
- ``slug`` URL-safe identifier (regex enforced at the API
  layer): ``^[a-z0-9][a-z0-9-]{0,62}$``. Same per-active-set
  unique posture as name.
- ``display_name`` optional human-readable label.
- ``status`` IN ``(active, suspended, deleted)`` via CHECK
  constraint. ``deleted`` is terminal — recovery requires a new
  tenant row, not a status flip back to active.
- ``settings_json`` JSONB for per-tenant config that doesn't
  warrant its own column yet.
- ``deleted_at`` nullable timestamp; ``status='deleted'``
  always co-occurs with a non-NULL ``deleted_at``. The model
  layer enforces the invariant.

Why PARTIAL unique indexes on (name) / (slug):

A soft-deleted tenant's identifiers should be reusable —
otherwise a typo on tenant creation poisons that name forever.
The partial filter ``WHERE deleted_at IS NULL`` makes the
constraint apply only to the active + suspended set, leaving
deleted rows free.

Idempotent guard mirrors the rest of the migration suite.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0095"
down_revision: Union[str, None] = "0094"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_table(name: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(name)


def _has_index(table: str, name: str) -> bool:
    return any(ix["name"] == name for ix in sa.inspect(op.get_bind()).get_indexes(table))


def upgrade() -> None:
    if _has_table("tenants"):
        return
    op.create_table(
        "tenants",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("name", sa.String(length=256), nullable=False),
        sa.Column("slug", sa.String(length=64), nullable=False),
        sa.Column("display_name", sa.String(length=256), nullable=True),
        sa.Column(
            "status",
            sa.String(length=16),
            nullable=False,
            server_default="active",
        ),
        sa.Column(
            "settings_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default="{}",
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('active', 'suspended', 'deleted')",
            name="ck_tenant_status",
        ),
        # Soft-delete consistency: a row in 'deleted' status
        # must carry a non-NULL deleted_at, and a non-deleted
        # row must NOT. Caught at the DB layer so a future
        # direct-SQL backfill can't land an inconsistent state.
        sa.CheckConstraint(
            "(status = 'deleted') = (deleted_at IS NOT NULL)",
            name="ck_tenant_deleted_at_consistency",
        ),
    )
    # Partial unique on name / slug — only the active + suspended
    # set must be unique. A soft-deleted tenant's identifiers
    # become reusable after deletion (e.g. a typoed slug doesn't
    # poison the namespace forever).
    op.create_index(
        "uq_tenants_name_active",
        "tenants",
        ["name"],
        unique=True,
        postgresql_where=sa.text("deleted_at IS NULL"),
    )
    op.create_index(
        "uq_tenants_slug_active",
        "tenants",
        ["slug"],
        unique=True,
        postgresql_where=sa.text("deleted_at IS NULL"),
    )
    op.create_index("ix_tenants_status", "tenants", ["status"])


def downgrade() -> None:
    if not _has_table("tenants"):
        return
    if _has_index("tenants", "ix_tenants_status"):
        op.drop_index("ix_tenants_status", table_name="tenants")
    if _has_index("tenants", "uq_tenants_slug_active"):
        op.drop_index("uq_tenants_slug_active", table_name="tenants")
    if _has_index("tenants", "uq_tenants_name_active"):
        op.drop_index("uq_tenants_name_active", table_name="tenants")
    op.drop_table("tenants")
