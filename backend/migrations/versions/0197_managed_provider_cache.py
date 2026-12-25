"""managed provider cache

Revision ID: 0197
Revises: 0196
Create Date: 2026-05-18 10:00:00.000000

Adds a tenant-scoped cache for normalized provider payloads used by
managed transforms such as geocoding and web enrichment.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0197"
down_revision: Union[str, None] = "0196"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "managed_provider_cache",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("provider", sa.String(length=64), nullable=False),
        sa.Column("operation_kind", sa.String(length=64), nullable=False),
        sa.Column("query_hash", sa.String(length=64), nullable=False),
        sa.Column("config_hash", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('ok','not_found')",
            name="ck_managed_provider_cache_status",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "tenant_id",
            "provider",
            "operation_kind",
            "query_hash",
            "config_hash",
            name="uq_managed_provider_cache_key",
            postgresql_nulls_not_distinct=True,
        ),
    )
    op.create_index(
        "ix_managed_provider_cache_expires_at",
        "managed_provider_cache",
        ["expires_at"],
        unique=False,
    )
    op.create_index(
        "ix_managed_provider_cache_lookup",
        "managed_provider_cache",
        ["tenant_id", "provider", "operation_kind", "query_hash", "config_hash"],
        unique=False,
    )
    op.create_index(
        op.f("ix_managed_provider_cache_tenant_id"),
        "managed_provider_cache",
        ["tenant_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_managed_provider_cache_tenant_id"), table_name="managed_provider_cache")
    op.drop_index("ix_managed_provider_cache_lookup", table_name="managed_provider_cache")
    op.drop_index("ix_managed_provider_cache_expires_at", table_name="managed_provider_cache")
    op.drop_table("managed_provider_cache")
