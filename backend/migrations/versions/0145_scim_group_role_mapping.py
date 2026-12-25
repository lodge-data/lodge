"""SCIM group-to-role mapping + IdP group snapshot (K04).

Adds two tables and one column.

``scim_group_role_mappings`` is the operator-managed bridge between
an IdP group identifier (``idp_group_id``, stable per RFC 7643) and
Lodge's role surfaces. Each mapping can grant tenant-wide admin
(``grants_admin=true``) and/or bind to an existing Lodge ``Group``
whose ``ProjectGroupMember`` rows carry per-project role grants.

``scim_idp_groups`` is the cached snapshot of every Group the IdP has
pushed via the new ``/scim/v2/Groups`` endpoints. The snapshot is what
the drift report joins against — without it, every drift query would
have to walk the IdP API on demand.

The ``external_id`` column on ``groups`` is the join key from a Lodge
Group back to its IdP-side group (so a SCIM Group push can land in
both tables coherently). Nullable: app-internal Lodge groups don't
have an IdP origin.

Revision ID: 0145
Revises: 0144
Create Date: 2026-05-01 22:00:00.000000
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0145"
down_revision: Union[str, None] = "0144"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "groups",
        sa.Column("external_id", sa.String(length=255), nullable=True),
    )
    op.create_index(
        "ix_groups_tenant_external_id",
        "groups",
        ["tenant_id", "external_id"],
        unique=True,
        postgresql_where=sa.text("external_id IS NOT NULL"),
    )

    op.create_table(
        "scim_group_role_mappings",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "tenant_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("tenants.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("idp_group_id", sa.String(length=255), nullable=False),
        sa.Column("idp_group_display", sa.String(length=512), nullable=True),
        sa.Column(
            "lodge_group_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("groups.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "grants_admin",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column(
            "created_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.UniqueConstraint(
            "tenant_id",
            "idp_group_id",
            name="uq_scim_group_role_mappings_tenant_group",
        ),
    )
    op.create_index(
        "ix_scim_group_role_mappings_tenant",
        "scim_group_role_mappings",
        ["tenant_id"],
    )

    op.create_table(
        "scim_idp_groups",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "tenant_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("tenants.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("idp_group_id", sa.String(length=255), nullable=False),
        sa.Column("display_name", sa.String(length=512), nullable=True),
        # Member list as a JSONB array of Lodge user UUIDs (resolved
        # from SCIM group member references at push time). Drift report
        # joins this against `scim_group_role_mappings` to compute who
        # SHOULD be admin vs who currently is.
        sa.Column(
            "member_user_ids",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column(
            "last_seen_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.UniqueConstraint(
            "tenant_id",
            "idp_group_id",
            name="uq_scim_idp_groups_tenant_group",
        ),
    )
    op.create_index(
        "ix_scim_idp_groups_tenant",
        "scim_idp_groups",
        ["tenant_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_scim_idp_groups_tenant", table_name="scim_idp_groups")
    op.drop_table("scim_idp_groups")
    op.drop_index("ix_scim_group_role_mappings_tenant", table_name="scim_group_role_mappings")
    op.drop_table("scim_group_role_mappings")
    op.drop_index("ix_groups_tenant_external_id", table_name="groups")
    op.drop_column("groups", "external_id")
