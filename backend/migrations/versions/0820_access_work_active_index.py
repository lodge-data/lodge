"""Index the access work still in flight, per project and kind.

Persona checks ask, for each project with personas, whether work that changes
access or a check of its own is still queued or running. The existing
``access_work`` indexes cover either the project without the status or the
status without the project, so those lookups read every finished row of the
project's history. A partial index over exactly the in-flight statuses stays
small, because finished work leaves it.

Revision ID: 0820
Revises: 0819
"""

import sqlalchemy as sa
from alembic import op

from backend.migrations.concurrent_indexes import (
    LONG_BUILD_LOCK_TIMEOUT_MS,
    drop_index_concurrently,
    ensure_index_concurrently,
)

revision = "0820"
down_revision = "0819"
branch_labels = None
depends_on = None

_INDEX = "ix_access_work_project_active"


def upgrade() -> None:
    ensure_index_concurrently(
        op,
        index_name=_INDEX,
        table_name="access_work",
        columns=["project_id", "kind"],
        where=sa.text("status IN ('queued', 'running', 'cancelling')"),
        expected_fragments=("(project_id, kind)", "queued", "cancelling"),
        build_lock_timeout_ms=LONG_BUILD_LOCK_TIMEOUT_MS,
    )


def downgrade() -> None:
    drop_index_concurrently(op, _INDEX)
