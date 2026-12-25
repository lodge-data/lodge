"""add first-class web corpus review labels

Revision ID: 0234
Revises: 0233
Create Date: 2026-05-31 12:30:00.000000
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0234"
down_revision: Union[str, None] = "0233"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "web_corpus_classifications",
        sa.Column("reviewed_action", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "web_corpus_classifications",
        sa.Column(
            "reviewed_labels_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
    )
    op.add_column(
        "web_corpus_classifications",
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "web_corpus_classifications",
        sa.Column("review_notes", sa.Text(), nullable=True),
    )
    op.create_index(
        "ix_web_corpus_classifications_reviewed_action",
        "web_corpus_classifications",
        ["reviewed_action"],
    )
    op.create_index(
        "ix_web_corpus_classifications_reviewed_at",
        "web_corpus_classifications",
        ["reviewed_at"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_web_corpus_classifications_reviewed_at",
        table_name="web_corpus_classifications",
    )
    op.drop_index(
        "ix_web_corpus_classifications_reviewed_action",
        table_name="web_corpus_classifications",
    )
    op.drop_column("web_corpus_classifications", "review_notes")
    op.drop_column("web_corpus_classifications", "reviewed_at")
    op.drop_column("web_corpus_classifications", "reviewed_labels_json")
    op.drop_column("web_corpus_classifications", "reviewed_action")
