"""create groups + group_members + project_group_members tables

Revision ID: 0057
Revises: 0056
Create Date: 2026-04-18 22:05:00.000000

See ``backend/models/group.py`` for the three-table design rationale.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0057"
down_revision: Union[str, None] = "0056"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_table(name: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(name)


def upgrade() -> None:
    if not _has_table("groups"):
        op.create_table(
            "groups",
            sa.Column("id", sa.Uuid(), primary_key=True),
            sa.Column("tenant_id", sa.Uuid(), nullable=True),
            sa.Column("name", sa.String(length=128), nullable=False),
            sa.Column("description", sa.Text(), nullable=True),
            sa.Column(
                "created_by",
                sa.Uuid(),
                sa.ForeignKey("users.id"),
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
        )
        op.create_index(
            "uq_group_tenant_name",
            "groups",
            ["tenant_id", "name"],
            unique=True,
            postgresql_nulls_not_distinct=True,
        )
        op.create_index("ix_group_name", "groups", ["name"])
        op.create_index("ix_group_tenant_id", "groups", ["tenant_id"])
        op.create_index("ix_group_created_by", "groups", ["created_by"])

    if not _has_table("group_members"):
        op.create_table(
            "group_members",
            sa.Column("id", sa.Uuid(), primary_key=True),
            sa.Column("tenant_id", sa.Uuid(), nullable=True),
            sa.Column(
                "group_id",
                sa.Uuid(),
                sa.ForeignKey("groups.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "user_id",
                sa.Uuid(),
                sa.ForeignKey("users.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "added_by",
                sa.Uuid(),
                sa.ForeignKey("users.id"),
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
        )
        op.create_unique_constraint(
            "uq_group_member_group_user",
            "group_members",
            ["group_id", "user_id"],
        )
        op.create_index("ix_group_member_group", "group_members", ["group_id"])
        op.create_index("ix_group_member_user", "group_members", ["user_id"])
        op.create_index("ix_group_member_tenant_id", "group_members", ["tenant_id"])
        op.create_index("ix_group_member_added_by", "group_members", ["added_by"])

    if not _has_table("project_group_members"):
        op.create_table(
            "project_group_members",
            sa.Column("id", sa.Uuid(), primary_key=True),
            sa.Column("tenant_id", sa.Uuid(), nullable=True),
            sa.Column(
                "project_id",
                sa.Uuid(),
                sa.ForeignKey("projects.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "group_id",
                sa.Uuid(),
                sa.ForeignKey("groups.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("role", sa.String(length=16), nullable=False),
            sa.Column(
                "added_by",
                sa.Uuid(),
                sa.ForeignKey("users.id"),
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
            sa.CheckConstraint(
                "role IN ('viewer', 'editor', 'admin')",
                name="ck_project_group_member_role",
            ),
        )
        op.create_unique_constraint(
            "uq_project_group_member_project_group",
            "project_group_members",
            ["project_id", "group_id"],
        )
        op.create_index(
            "ix_project_group_member_project",
            "project_group_members",
            ["project_id"],
        )
        op.create_index(
            "ix_project_group_member_group",
            "project_group_members",
            ["group_id"],
        )
        op.create_index(
            "ix_project_group_member_tenant_id",
            "project_group_members",
            ["tenant_id"],
        )
        op.create_index(
            "ix_project_group_member_added_by",
            "project_group_members",
            ["added_by"],
        )


def downgrade() -> None:
    for idx in (
        "ix_project_group_member_added_by",
        "ix_project_group_member_tenant_id",
        "ix_project_group_member_group",
        "ix_project_group_member_project",
    ):
        op.drop_index(idx, table_name="project_group_members")
    op.drop_constraint(
        "uq_project_group_member_project_group",
        "project_group_members",
        type_="unique",
    )
    op.drop_table("project_group_members")

    for idx in (
        "ix_group_member_added_by",
        "ix_group_member_tenant_id",
        "ix_group_member_user",
        "ix_group_member_group",
    ):
        op.drop_index(idx, table_name="group_members")
    op.drop_constraint(
        "uq_group_member_group_user",
        "group_members",
        type_="unique",
    )
    op.drop_table("group_members")

    for idx in (
        "ix_group_created_by",
        "ix_group_tenant_id",
        "ix_group_name",
        "uq_group_tenant_name",
    ):
        op.drop_index(idx, table_name="groups")
    op.drop_table("groups")
