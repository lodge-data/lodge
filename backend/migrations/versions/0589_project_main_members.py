"""Membership tables for merge by membership (inactive).

Revision ID: 0589
Revises: 0588
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "0589"
down_revision = "0588"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "project_branches",
        sa.Column("purpose", sa.Text(), nullable=False, server_default="user"),
    )
    op.create_check_constraint(
        "ck_project_branch_purpose",
        "project_branches",
        "purpose IN ('user','merge_residual')",
    )
    op.create_table(
        "project_main_members",
        sa.Column(
            "branch_id", UUID(as_uuid=True), sa.ForeignKey("project_branches.id"), primary_key=True
        ),
        sa.Column(
            "project_id",
            UUID(as_uuid=True),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("tenant_id", UUID(as_uuid=True), nullable=True),
        sa.Column(
            "merge_run_id",
            UUID(as_uuid=True),
            sa.ForeignKey("project_branch_merge_runs.id"),
            nullable=False,
        ),
        sa.Column(
            "commit_id",
            UUID(as_uuid=True),
            sa.ForeignKey("project_branch_commits.id"),
            nullable=False,
        ),
        sa.Column(
            "residual_branch_id",
            UUID(as_uuid=True),
            sa.ForeignKey("project_branches.id"),
            nullable=True,
        ),
        sa.Column("state", sa.String(length=16), nullable=False),
        sa.Column("joined_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("compacted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("state IN ('member','compacted')", name="ck_project_main_member_state"),
    )
    op.create_index("ix_project_main_members_project_id", "project_main_members", ["project_id"])
    op.create_index("ix_project_main_members_tenant_id", "project_main_members", ["tenant_id"])
    op.create_index(
        "ix_project_main_members_active",
        "project_main_members",
        ["branch_id"],
        postgresql_where=sa.text("state = 'member'"),
    )
    op.create_table(
        "project_main_compaction_cursors",
        sa.Column(
            "branch_id",
            UUID(as_uuid=True),
            sa.ForeignKey("project_main_members.branch_id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("table_name", sa.String(length=128), primary_key=True),
        sa.Column("tenant_id", UUID(as_uuid=True), nullable=True),
        sa.Column("next_block", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("rows_relabelled", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_project_main_compaction_cursors_tenant_id",
        "project_main_compaction_cursors",
        ["tenant_id"],
    )


def downgrade() -> None:
    op.drop_table("project_main_compaction_cursors")
    op.drop_table("project_main_members")
    op.drop_constraint("ck_project_branch_purpose", "project_branches")
    op.drop_column("project_branches", "purpose")
