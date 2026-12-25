"""Record an operation run's Idempotency-Key, unique per project and proposer.

``POST /api/ontology/operation-runs`` with ``execute: true`` commits the run and
then applies its effects. A client that retried after a timeout created a
second run and applied the effects twice. The creator's key and a digest of the
request are stored on the run, so a retry returns the first run and a reused
key with a different request is refused.

Both columns are nullable with no default, a metadata-only change; the brief
ACCESS EXCLUSIVE gives up after 5 s rather than queue every reader behind it.
The unique index is partial on ``idempotency_key IS NOT NULL`` (every existing
row is NULL) and builds CONCURRENTLY so writers keep going. ``proposed_by`` is
nullable (ON DELETE SET NULL), and the index keeps NULLs distinct, so deleting
a person never makes two of their runs collide.

Revision ID: 0914_operation_run_idempotency
Revises: 0913_app_templates
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

from backend.migrations.concurrent_indexes import (
    LONG_BUILD_LOCK_TIMEOUT_MS,
    drop_index_concurrently,
    ensure_index_concurrently,
)

revision = "0914_operation_run_idempotency"
down_revision = "0913_app_templates"
branch_labels = None
depends_on = None

_TABLE = "ontology_operation_runs"
_INDEX = "ux_ontology_operation_runs_idempotency"


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(f"""
        ALTER TABLE {_TABLE}
            ADD COLUMN IF NOT EXISTS idempotency_key varchar(200),
            ADD COLUMN IF NOT EXISTS request_digest varchar(64)
    """)
    ensure_index_concurrently(
        op,
        index_name=_INDEX,
        table_name=_TABLE,
        columns=["project_id", "proposed_by", "idempotency_key"],
        unique=True,
        where=sa.text("idempotency_key IS NOT NULL"),
        expected_fragments=(
            "unique index",
            f"on public.{_TABLE} using btree (project_id, proposed_by, idempotency_key)",
            "where (idempotency_key is not null)",
        ),
        unexpected_fragments=("nulls not distinct",),
        build_lock_timeout_ms=LONG_BUILD_LOCK_TIMEOUT_MS,
    )


def downgrade() -> None:
    drop_index_concurrently(op, _INDEX)
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(f"""
        ALTER TABLE {_TABLE}
            DROP COLUMN IF EXISTS request_digest,
            DROP COLUMN IF EXISTS idempotency_key
    """)
