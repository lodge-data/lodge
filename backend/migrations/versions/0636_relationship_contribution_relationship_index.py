"""Index relationship contributions by the relationship they support.

A layered merge moves the contributions of a committed relationship working
copy onto the copy's Main row, and evicts those of an uncommitted copy to the
residual branch. Both statements find the rows by ``relationship_id``, which no
index led with: each batch read every contribution the branch labelled and
filtered them, so a merge with many relationship copies made one pass over the
branch's contributions per batch. The index makes
each copy a lookup.

The build is concurrent, so writers are not blocked, and it uses the long build
wait because materialization transactions write this table for minutes.
"""

from __future__ import annotations

from alembic import op

from backend.migrations.concurrent_indexes import (
    LONG_BUILD_LOCK_TIMEOUT_MS,
    drop_index_concurrently,
    ensure_index_concurrently,
)

revision = "0636"
down_revision = "0635"
branch_labels = None
depends_on = None

_INDEX = "ix_ontology_relationship_contrib_relationship"


def upgrade() -> None:
    ensure_index_concurrently(
        op,
        index_name=_INDEX,
        table_name="ontology_relationship_contributions",
        columns=["relationship_id"],
        expected_fragments=("(relationship_id)",),
        build_lock_timeout_ms=LONG_BUILD_LOCK_TIMEOUT_MS,
    )


def downgrade() -> None:
    drop_index_concurrently(op, _INDEX, attempts=5)
