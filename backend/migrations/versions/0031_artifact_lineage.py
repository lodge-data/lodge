"""add artifact lineage fields

Revision ID: 0031
Revises: 0030
Create Date: 2026-04-17 00:00:00.000000

Adds ``parent_publication_id`` to ``published_datasets`` for the
copy-on-open + re-publish lineage DAG, and ``seeded_from_artifact_id``
+ ``seeded_workspace_state`` on ``conversations`` so opening an
artifact in a new chat preserves both the origin pointer and the
starting workspace state.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0031"
down_revision: Union[str, None] = "0030"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "published_datasets",
        sa.Column(
            "parent_publication_id",
            sa.Uuid(),
            sa.ForeignKey("published_datasets.id"),
            nullable=True,
        ),
    )
    op.create_index(
        "ix_published_datasets_parent_publication_id",
        "published_datasets",
        ["parent_publication_id"],
    )

    op.add_column(
        "conversations",
        sa.Column(
            "seeded_from_artifact_id",
            sa.Uuid(),
            sa.ForeignKey("published_datasets.id"),
            nullable=True,
        ),
    )
    op.create_index(
        "ix_conversations_seeded_from_artifact_id",
        "conversations",
        ["seeded_from_artifact_id"],
    )
    op.add_column(
        "conversations",
        sa.Column(
            "seeded_workspace_state",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
    )


def downgrade() -> None:
    op.drop_column("conversations", "seeded_workspace_state")
    op.drop_index(
        "ix_conversations_seeded_from_artifact_id",
        table_name="conversations",
    )
    op.drop_column("conversations", "seeded_from_artifact_id")
    op.drop_index(
        "ix_published_datasets_parent_publication_id",
        table_name="published_datasets",
    )
    op.drop_column("published_datasets", "parent_publication_id")
