"""Record the exact Terms of Service version accepted at signup."""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0474"
down_revision: Union[str, None] = "0473"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_PREVIOUS_TERMS_VERSION = "2026-07-20"


def upgrade() -> None:
    op.add_column(
        "self_serve_signups",
        sa.Column("terms_version", sa.String(length=32), nullable=True),
    )
    op.execute(
        sa.text(
            "UPDATE self_serve_signups "
            "SET terms_version = :version "
            "WHERE terms_version IS NULL"
        ).bindparams(version=_PREVIOUS_TERMS_VERSION)
    )
    op.alter_column("self_serve_signups", "terms_version", nullable=False)


def downgrade() -> None:
    op.drop_column("self_serve_signups", "terms_version")
