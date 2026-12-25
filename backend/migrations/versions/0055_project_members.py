"""create project_members table

Revision ID: 0055
Revises: 0054
Create Date: 2026-04-18 21:40:00.000000

Explicit project membership with role (viewer / editor / admin).
Project owners do NOT live in this table — they hold implicit admin
via ``projects.owner_id``. See ``backend/models/project_member.py``.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0055"
down_revision: Union[str, None] = "0054"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_table(name: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(name)


def upgrade() -> None:
    if _has_table("project_members"):
        return
    op.create_table(
        "project_members",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column(
            "project_id",
            sa.Uuid(),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "user_id",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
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
            name="ck_project_member_role",
        ),
    )
    op.create_unique_constraint(
        "uq_project_member_project_user",
        "project_members",
        ["project_id", "user_id"],
    )
    op.create_index(
        "ix_project_member_project",
        "project_members",
        ["project_id"],
    )
    op.create_index(
        "ix_project_member_user",
        "project_members",
        ["user_id"],
    )
    op.create_index(
        "ix_project_member_tenant_id",
        "project_members",
        ["tenant_id"],
    )
    op.create_index(
        "ix_project_member_added_by",
        "project_members",
        ["added_by"],
    )


def downgrade() -> None:
    op.drop_index("ix_project_member_added_by", table_name="project_members")
    op.drop_index("ix_project_member_tenant_id", table_name="project_members")
    op.drop_index("ix_project_member_user", table_name="project_members")
    op.drop_index("ix_project_member_project", table_name="project_members")
    op.drop_constraint(
        "uq_project_member_project_user",
        "project_members",
        type_="unique",
    )
    op.drop_table("project_members")
