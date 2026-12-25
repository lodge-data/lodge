"""add qualitative version-control schema

Revision ID: 0139
Revises: 0138
Create Date: 2026-04-30
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0139"
down_revision = "0138"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "qualitative_branches",
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("head_commit_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("is_default", sa.Boolean(), nullable=False),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["qualitative_workspaces.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "workspace_id",
            "name",
            name="uq_qualitative_branch_workspace_name",
        ),
    )
    op.create_index(
        op.f("ix_qualitative_branches_archived_at"),
        "qualitative_branches",
        ["archived_at"],
    )
    op.create_index(
        op.f("ix_qualitative_branches_head_commit_id"),
        "qualitative_branches",
        ["head_commit_id"],
    )
    op.create_index(
        op.f("ix_qualitative_branches_is_default"),
        "qualitative_branches",
        ["is_default"],
    )
    op.create_index(
        op.f("ix_qualitative_branches_name"),
        "qualitative_branches",
        ["name"],
    )
    op.create_index(
        op.f("ix_qualitative_branches_tenant_id"),
        "qualitative_branches",
        ["tenant_id"],
    )
    op.create_index(
        op.f("ix_qualitative_branches_workspace_id"),
        "qualitative_branches",
        ["workspace_id"],
    )
    op.create_index(
        "ix_qualitative_branches_workspace_head",
        "qualitative_branches",
        ["workspace_id", "head_commit_id"],
    )
    op.create_index(
        "uq_qualitative_branches_default_per_workspace",
        "qualitative_branches",
        ["workspace_id"],
        unique=True,
        postgresql_where=sa.text("is_default"),
    )

    op.create_table(
        "qualitative_commits",
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("branch_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("parent_commit_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("message", sa.Text(), nullable=True),
        sa.Column("snapshot_hash", sa.String(length=128), nullable=False),
        sa.Column("snapshot", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("metadata_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("mutation_count", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["branch_id"],
            ["qualitative_branches.id"],
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["created_by"],
            ["users.id"],
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["parent_commit_id"],
            ["qualitative_commits.id"],
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["qualitative_workspaces.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "workspace_id",
            "snapshot_hash",
            name="uq_qualitative_commit_workspace_hash",
        ),
    )
    op.create_index(
        op.f("ix_qualitative_commits_branch_id"),
        "qualitative_commits",
        ["branch_id"],
    )
    op.create_index(
        op.f("ix_qualitative_commits_created_by"),
        "qualitative_commits",
        ["created_by"],
    )
    op.create_index(
        op.f("ix_qualitative_commits_parent_commit_id"),
        "qualitative_commits",
        ["parent_commit_id"],
    )
    op.create_index(
        op.f("ix_qualitative_commits_snapshot_hash"),
        "qualitative_commits",
        ["snapshot_hash"],
    )
    op.create_index(
        op.f("ix_qualitative_commits_tenant_id"),
        "qualitative_commits",
        ["tenant_id"],
    )
    op.create_index(
        op.f("ix_qualitative_commits_workspace_id"),
        "qualitative_commits",
        ["workspace_id"],
    )
    op.create_index(
        "ix_qualitative_commits_branch_created",
        "qualitative_commits",
        ["branch_id", "created_at"],
    )
    op.create_index(
        "ix_qualitative_commits_workspace_created",
        "qualitative_commits",
        ["workspace_id", "created_at"],
    )
    op.create_foreign_key(
        "fk_qualitative_branches_head_commit_id",
        "qualitative_branches",
        "qualitative_commits",
        ["head_commit_id"],
        ["id"],
        ondelete="SET NULL",
    )

    op.create_table(
        "qualitative_checkouts",
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("branch_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("commit_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("working_state", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.CheckConstraint(
            "status IN ('clean', 'dirty', 'detached')",
            name="ck_qualitative_checkout_status",
        ),
        sa.ForeignKeyConstraint(
            ["branch_id"],
            ["qualitative_branches.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["commit_id"],
            ["qualitative_commits.id"],
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["qualitative_workspaces.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "workspace_id",
            "user_id",
            name="uq_qualitative_checkout_workspace_user",
        ),
    )
    op.create_index(
        op.f("ix_qualitative_checkouts_branch_id"),
        "qualitative_checkouts",
        ["branch_id"],
    )
    op.create_index(
        op.f("ix_qualitative_checkouts_commit_id"),
        "qualitative_checkouts",
        ["commit_id"],
    )
    op.create_index(
        op.f("ix_qualitative_checkouts_tenant_id"),
        "qualitative_checkouts",
        ["tenant_id"],
    )
    op.create_index(
        op.f("ix_qualitative_checkouts_user_id"),
        "qualitative_checkouts",
        ["user_id"],
    )
    op.create_index(
        op.f("ix_qualitative_checkouts_workspace_id"),
        "qualitative_checkouts",
        ["workspace_id"],
    )
    op.create_index(
        "ix_qualitative_checkouts_workspace_branch",
        "qualitative_checkouts",
        ["workspace_id", "branch_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_qualitative_checkouts_workspace_branch",
        table_name="qualitative_checkouts",
    )
    op.drop_index(
        op.f("ix_qualitative_checkouts_workspace_id"),
        table_name="qualitative_checkouts",
    )
    op.drop_index(
        op.f("ix_qualitative_checkouts_user_id"),
        table_name="qualitative_checkouts",
    )
    op.drop_index(
        op.f("ix_qualitative_checkouts_tenant_id"),
        table_name="qualitative_checkouts",
    )
    op.drop_index(
        op.f("ix_qualitative_checkouts_commit_id"),
        table_name="qualitative_checkouts",
    )
    op.drop_index(
        op.f("ix_qualitative_checkouts_branch_id"),
        table_name="qualitative_checkouts",
    )
    op.drop_table("qualitative_checkouts")

    op.drop_constraint(
        "fk_qualitative_branches_head_commit_id",
        "qualitative_branches",
        type_="foreignkey",
    )
    op.drop_index(
        "ix_qualitative_commits_workspace_created",
        table_name="qualitative_commits",
    )
    op.drop_index(
        "ix_qualitative_commits_branch_created",
        table_name="qualitative_commits",
    )
    op.drop_index(
        op.f("ix_qualitative_commits_workspace_id"),
        table_name="qualitative_commits",
    )
    op.drop_index(
        op.f("ix_qualitative_commits_tenant_id"),
        table_name="qualitative_commits",
    )
    op.drop_index(
        op.f("ix_qualitative_commits_snapshot_hash"),
        table_name="qualitative_commits",
    )
    op.drop_index(
        op.f("ix_qualitative_commits_parent_commit_id"),
        table_name="qualitative_commits",
    )
    op.drop_index(
        op.f("ix_qualitative_commits_created_by"),
        table_name="qualitative_commits",
    )
    op.drop_index(
        op.f("ix_qualitative_commits_branch_id"),
        table_name="qualitative_commits",
    )
    op.drop_table("qualitative_commits")

    op.drop_index(
        "uq_qualitative_branches_default_per_workspace",
        table_name="qualitative_branches",
    )
    op.drop_index(
        "ix_qualitative_branches_workspace_head",
        table_name="qualitative_branches",
    )
    op.drop_index(
        op.f("ix_qualitative_branches_workspace_id"),
        table_name="qualitative_branches",
    )
    op.drop_index(
        op.f("ix_qualitative_branches_tenant_id"),
        table_name="qualitative_branches",
    )
    op.drop_index(
        op.f("ix_qualitative_branches_name"),
        table_name="qualitative_branches",
    )
    op.drop_index(
        op.f("ix_qualitative_branches_is_default"),
        table_name="qualitative_branches",
    )
    op.drop_index(
        op.f("ix_qualitative_branches_head_commit_id"),
        table_name="qualitative_branches",
    )
    op.drop_index(
        op.f("ix_qualitative_branches_archived_at"),
        table_name="qualitative_branches",
    )
    op.drop_table("qualitative_branches")
