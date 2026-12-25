"""add export_controls column + us_person_certified

Revision ID: 0080
Revises: 0079
Create Date: 2026-04-24 02:55:00.000000

Project-level ITAR/EAR classification + per-user US-person
certification. The compliance gate in
:mod:`backend.modules.compliance.export_controls` blocks access to
ITAR/EAR-classified project data when the caller isn't certified.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0080"
down_revision: Union[str, None] = "0079"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_column(table: str, column: str) -> bool:
    cols = {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}
    return column in cols


def upgrade() -> None:
    if not _has_column("projects", "export_controls"):
        op.add_column(
            "projects",
            sa.Column("export_controls", JSONB, nullable=True),
        )
    if not _has_column("users", "us_person_certified"):
        op.add_column(
            "users",
            sa.Column(
                "us_person_certified",
                sa.Boolean(),
                nullable=False,
                server_default=sa.false(),
            ),
        )


def downgrade() -> None:
    if _has_column("users", "us_person_certified"):
        op.drop_column("users", "us_person_certified")
    if _has_column("projects", "export_controls"):
        op.drop_column("projects", "export_controls")
