"""tenant_custom_domains

Revision ID: 0110
Revises: 0109
Create Date: 2026-04-28 00:00:00.000000

Per-tenant custom-domain bindings for Host-header tenant resolution. A tenant
whose login page lives at ``acme.example.com`` can have the right branding
rendered without requiring a slug in the URL.

Each row binds one fully-qualified hostname (lowercased,
RFC-1123 shape) to one tenant. Domain uniqueness is enforced
across the entire installation (a hostname can only point at
one tenant) — operators that share a tenant across multiple
hostnames add multiple rows.

Operators are responsible for confirming customer DNS ownership before creating
the row. The enforcement boundary is admin access to the tenant-domain write
API.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0110"
down_revision: Union[str, None] = "0109"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_table(name: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(name)


def upgrade() -> None:
    if _has_table("tenant_custom_domains"):
        return
    op.create_table(
        "tenant_custom_domains",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("domain", sa.String(length=253), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            ondelete="CASCADE",
            name="fk_tenant_custom_domains_tenant_id",
        ),
        sa.UniqueConstraint("domain", name="uq_tenant_custom_domains_domain"),
    )
    op.create_index(
        "ix_tenant_custom_domains_tenant_id",
        "tenant_custom_domains",
        ["tenant_id"],
    )


def downgrade() -> None:
    if not _has_table("tenant_custom_domains"):
        return
    # ``if_exists=True`` so a partial-upgrade rollback (table
    # created but index never landed) doesn't raise on the
    # missing index.
    op.drop_index(
        "ix_tenant_custom_domains_tenant_id",
        table_name="tenant_custom_domains",
        if_exists=True,
    )
    op.drop_table("tenant_custom_domains")
