"""Add narrowing audience policies for project assets."""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0471"
down_revision: Union[str, None] = "0470"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "asset_audience_policies",
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("asset_kind", sa.String(length=64), nullable=False),
        sa.Column("asset_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("updated_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"]),
        sa.ForeignKeyConstraint(["updated_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "tenant_id",
            "asset_kind",
            "asset_id",
            name="uq_asset_audience_policy_asset",
            postgresql_nulls_not_distinct=True,
        ),
    )
    op.create_index(
        "ix_asset_audience_policy_project",
        "asset_audience_policies",
        ["tenant_id", "project_id"],
    )
    op.create_index(
        "ix_asset_audience_policies_tenant_id",
        "asset_audience_policies",
        ["tenant_id"],
    )
    op.create_index(
        "ix_asset_audience_policies_created_by",
        "asset_audience_policies",
        ["created_by"],
    )
    op.create_index(
        "ix_asset_audience_policies_updated_by",
        "asset_audience_policies",
        ["updated_by"],
    )

    op.create_table(
        "asset_audience_grants",
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("policy_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("principal_kind", sa.String(length=16), nullable=False),
        sa.Column("principal_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("added_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.CheckConstraint(
            "principal_kind IN ('user', 'group', 'role')",
            name="ck_asset_audience_grant_principal_kind",
        ),
        sa.ForeignKeyConstraint(
            ["policy_id"], ["asset_audience_policies.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["added_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "policy_id",
            "principal_kind",
            "principal_id",
            name="uq_asset_audience_grant_principal",
        ),
    )
    op.create_index(
        "ix_asset_audience_grant_policy",
        "asset_audience_grants",
        ["policy_id"],
    )
    op.create_index(
        "ix_asset_audience_grant_principal",
        "asset_audience_grants",
        ["tenant_id", "principal_kind", "principal_id"],
    )
    op.create_index(
        "ix_asset_audience_grants_tenant_id",
        "asset_audience_grants",
        ["tenant_id"],
    )
    op.create_index(
        "ix_asset_audience_grants_added_by",
        "asset_audience_grants",
        ["added_by"],
    )


def downgrade() -> None:
    op.drop_table("asset_audience_grants")
    op.drop_table("asset_audience_policies")
