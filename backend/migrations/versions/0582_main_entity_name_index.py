"""Index exact Main entity-name checks without searching the global trigram index.

Revision ID: 0582
Revises: 0581
"""

import sqlalchemy as sa
from alembic import op

from backend.migrations.concurrent_indexes import (
    drop_index_concurrently,
    ensure_index_concurrently,
)

revision = "0582"
down_revision = "0581"
branch_labels = None
depends_on = None

_INDEX = "ix_entities_main_active_name"


def upgrade() -> None:
    ensure_index_concurrently(
        op,
        index_name=_INDEX,
        table_name="entities",
        columns=["project_id", "canonical_name"],
        where=sa.text("archived_at IS NULL AND project_branch_id IS NULL"),
        expected_fragments=(
            "using btree (project_id, canonical_name)",
            "where ((archived_at is null) and (project_branch_id is null))",
        ),
    )


def downgrade() -> None:
    drop_index_concurrently(op, _INDEX)
