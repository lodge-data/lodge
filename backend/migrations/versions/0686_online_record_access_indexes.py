"""Build record access indexes after releasing the schema-change locks."""

from importlib import import_module

import sqlalchemy as sa
from alembic import op

from backend.migrations.concurrent_indexes import (
    LONG_BUILD_LOCK_TIMEOUT_MS,
    drop_index_concurrently,
    ensure_index_concurrently,
)

revision = "0686"
down_revision = "0685"
branch_labels = None
depends_on = None

_TABLES = import_module("backend.migrations.versions.0680a_record_access_policies")._TABLES


def upgrade() -> None:
    for table in _TABLES:
        ensure_index_concurrently(
            op,
            index_name=f"ix_{table}_access_tuple",
            table_name=table,
            columns=["access_tuple_id"],
            where=sa.text("access_tuple_id IS NOT NULL"),
            expected_fragments=(
                f"on public.{table} using btree (access_tuple_id)",
                "where (access_tuple_id is not null)",
            ),
            build_lock_timeout_ms=LONG_BUILD_LOCK_TIMEOUT_MS,
        )


def downgrade() -> None:
    for table in reversed(_TABLES):
        drop_index_concurrently(op, f"ix_{table}_access_tuple", attempts=5)
