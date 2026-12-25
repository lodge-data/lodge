"""add ferpa_protected column to projects

Revision ID: 0081
Revises: 0080
Create Date: 2026-04-24 03:15:00.000000

Flag for FERPA-protected projects (20 U.S.C. §1232g). The compliance
hook in :mod:`backend.modules.compliance.ferpa` emits a
``ferpa.disclosure`` audit event on every content-bearing read against
flagged projects — the distinctive FERPA requirement is the
disclosure-logging trail, not stricter authorization.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0081"
down_revision: Union[str, None] = "0080"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_column(table: str, column: str) -> bool:
    cols = {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}
    return column in cols


def upgrade() -> None:
    if not _has_column("projects", "ferpa_protected"):
        op.add_column(
            "projects",
            sa.Column(
                "ferpa_protected",
                sa.Boolean(),
                nullable=False,
                server_default=sa.false(),
            ),
        )


def downgrade() -> None:
    if _has_column("projects", "ferpa_protected"):
        op.drop_column("projects", "ferpa_protected")
