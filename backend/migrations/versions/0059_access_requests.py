"""create access_requests table

Revision ID: 0059
Revises: 0058
Create Date: 2026-04-18 22:55:00.000000

Per-project access-request workflow. See
``backend/models/access_request.py`` for rationale.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0059"
down_revision: Union[str, None] = "0058"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_table(name: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(name)


def upgrade() -> None:
    if _has_table("access_requests"):
        return
    op.create_table(
        "access_requests",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column(
            "project_id",
            sa.Uuid(),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "requested_by",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("requested_role", sa.String(length=16), nullable=False),
        sa.Column(
            "status",
            sa.String(length=16),
            nullable=False,
            server_default="pending",
        ),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column(
            "decided_by",
            sa.Uuid(),
            sa.ForeignKey("users.id"),
            nullable=True,
        ),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decision_note", sa.Text(), nullable=True),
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
            "status IN ('pending', 'approved', 'denied')",
            name="ck_access_request_status",
        ),
        sa.CheckConstraint(
            "requested_role IN ('viewer', 'editor', 'admin')",
            name="ck_access_request_role",
        ),
    )
    op.create_index("ix_access_request_project", "access_requests", ["project_id"])
    op.create_index("ix_access_request_requester", "access_requests", ["requested_by"])
    op.create_index("ix_access_request_status", "access_requests", ["status"])
    op.create_index("ix_access_request_tenant_id", "access_requests", ["tenant_id"])
    op.create_index("ix_access_request_decided_by", "access_requests", ["decided_by"])
    op.create_index("ix_access_request_decided_at", "access_requests", ["decided_at"])


def downgrade() -> None:
    for idx in (
        "ix_access_request_decided_at",
        "ix_access_request_decided_by",
        "ix_access_request_tenant_id",
        "ix_access_request_status",
        "ix_access_request_requester",
        "ix_access_request_project",
    ):
        op.drop_index(idx, table_name="access_requests")
    op.drop_table("access_requests")
