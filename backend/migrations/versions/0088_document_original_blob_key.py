"""add Document.original_blob_key column

Revision ID: 0088
Revises: 0087
Create Date: 2026-04-26 03:00:00.000000

Persists the object-storage key under which the document's
original bytes are stored. New uploads and connector syncs write
the bytes to the configured object-storage backend and stamp this
column.

Existing documents stay ``NULL`` here: their original bytes were
already TTL-evicted from the upload staging Redis key by the time
this migration shipped — there's nothing to backfill. Readers of
``document.chunks`` must handle the NULL case by falling back to
the join+rechunk path on existing chunks.

Additive only: nullable column, no index (we read it by document
PK, never query by blob key), no constraint. Idempotent guard
mirrors the rest of the migration suite.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0088"
down_revision: Union[str, None] = "0087"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_column(table: str, column: str) -> bool:
    cols = {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}
    return column in cols


def upgrade() -> None:
    if not _has_column("documents", "original_blob_key"):
        op.add_column(
            "documents",
            sa.Column(
                "original_blob_key",
                sa.String(length=512),
                nullable=True,
            ),
        )


def downgrade() -> None:
    if _has_column("documents", "original_blob_key"):
        op.drop_column("documents", "original_blob_key")
