"""user.locale_preference

Revision ID: 0112
Revises: 0111
Create Date: 2026-04-28 00:00:00.000000

Per-user locale preference column. Stores a BCP-47 language tag
(``"en"``, ``"en-US"``, ``"pt-BR"``, etc.). NULL means the user
hasn't expressed a preference; the frontend falls back to the
tenant's ``default_locale`` from :class:`BrandingSettings` and
finally to ``"en"`` if that's also absent.

Stored as a VARCHAR (not a Postgres enum) so the supported-locale
set can grow in :mod:`backend.modules.tenants.locales` without
requiring a follow-on migration. Column width 16 covers every
practical BCP-47 shape (the longest commonly-used tag,
``"sr-Latn-RS"``, is 10 chars; the BCP-47 max in practice is well
under 16).
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0112"
down_revision: Union[str, None] = "0111"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_column(table: str, column: str) -> bool:
    inspector = sa.inspect(op.get_bind())
    if not inspector.has_table(table):
        return False
    return any(c["name"] == column for c in inspector.get_columns(table))


def upgrade() -> None:
    if _has_column("users", "locale_preference"):
        return
    op.add_column(
        "users",
        sa.Column("locale_preference", sa.String(length=16), nullable=True),
    )


def downgrade() -> None:
    if not _has_column("users", "locale_preference"):
        return
    op.drop_column("users", "locale_preference")
