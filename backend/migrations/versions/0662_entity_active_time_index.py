"""Index the active time ranges used by entity briefs and nearby activity.

Revision ID: 0662
Revises: 0661
"""

import sqlalchemy as sa
from alembic import op

from backend.migrations.concurrent_indexes import (
    LONG_BUILD_LOCK_TIMEOUT_MS,
    drop_index_concurrently,
    ensure_index_concurrently,
)

revision = "0662"
down_revision = "0661"
branch_labels = None
depends_on = None

_INDEX = "ix_entities_active_type_valid_time"


def upgrade() -> None:
    ensure_index_concurrently(
        op,
        index_name=_INDEX,
        table_name="entities",
        columns=["project_id", "entity_type", "valid_to", "valid_from"],
        where=sa.text("archived_at IS NULL"),
        expected_fragments=(
            "(project_id, entity_type, valid_to, valid_from)",
            "archived_at is null",
        ),
        build_lock_timeout_ms=LONG_BUILD_LOCK_TIMEOUT_MS,
    )
    with op.get_context().autocommit_block():
        op.execute("ANALYZE entities")


def downgrade() -> None:
    drop_index_concurrently(op, _INDEX, attempts=5)
