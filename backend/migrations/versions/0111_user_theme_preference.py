"""user.theme_preference

Revision ID: 0111
Revises: 0110
Create Date: 2026-04-28 00:00:00.000000

Per-user theme preference column. Stores the user's chosen
theme — ``"light"``, ``"dark"``, or ``"system"`` (= follow OS
preference). NULL means the user hasn't expressed a preference;
the frontend falls back to the tenant's ``default_theme`` from
:class:`BrandingSettings` and finally to ``"system"`` if that's
also absent.

Stored as a plain VARCHAR (no enum type) because the value set
might extend to ``"high-contrast"`` / ``"sepia"`` later, and an
enum would require a migration to add a value. The Pydantic
validator in :mod:`backend.modules.tenants.themes` is the single
source of truth for what's accepted.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0111"
down_revision: Union[str, None] = "0110"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_column(table: str, column: str) -> bool:
    inspector = sa.inspect(op.get_bind())
    if not inspector.has_table(table):
        return False
    return any(c["name"] == column for c in inspector.get_columns(table))


def upgrade() -> None:
    if _has_column("users", "theme_preference"):
        return
    op.add_column(
        "users",
        sa.Column("theme_preference", sa.String(length=16), nullable=True),
    )


def downgrade() -> None:
    if not _has_column("users", "theme_preference"):
        return
    op.drop_column("users", "theme_preference")
