"""add content_hash to data_tables for ingest idempotency

Revision ID: 0159
Revises: 0158
Create Date: 2026-05-03 21:00:00.000000

Async chunked ingest needs an idempotency key so a connector retry that
re-emits the same source bytes doesn't duplicate-ingest. Hash of the
parsed source bytes lives on the `data_tables` row; the worker checks
it before re-running the parse + COPY.

Nullable on existing rows because this column backfills metadata for
already-ingested tables. The value is unique per project so two projects can
independently ingest the same source without collision. The hash is
informational on connector-driven syncs, which already dedupe on
`(project_id, connector_config_id, source_path)`; the unique constraint is
what dedupes the manual-upload path.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0159"
down_revision: Union[str, None] = "0158"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_column(table: str, column: str) -> bool:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    return any(c["name"] == column for c in inspector.get_columns(table))


def upgrade() -> None:
    if not _has_column("data_tables", "content_hash"):
        op.add_column(
            "data_tables",
            sa.Column("content_hash", sa.String(length=64), nullable=True),
        )
        op.create_index(
            "uq_data_tables_project_content_hash",
            "data_tables",
            ["project_id", "content_hash"],
            unique=True,
            postgresql_where=sa.text("content_hash IS NOT NULL AND archived_at IS NULL"),
        )


def downgrade() -> None:
    if _has_column("data_tables", "content_hash"):
        op.drop_index("uq_data_tables_project_content_hash", table_name="data_tables")
        op.drop_column("data_tables", "content_hash")
