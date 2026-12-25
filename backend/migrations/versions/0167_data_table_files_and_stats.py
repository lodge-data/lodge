"""data_table_files + data_table_stats: file-as-first-class for delta commits

Revision ID: 0167
Revises: 0166
Create Date: 2026-05-04 16:00:00.000000

Phase G of the tabular plan. Until now every commit wrote one parquet
holding the full table (snapshot mode); a daily-syncing connector
re-copied the entire dataset every night. To support append + upsert
we need files to be first-class objects with their own lifecycle —
``begin_transaction_id`` / ``end_transaction_id`` brackets — instead
of one-parquet-per-transaction.

Patterns adopted from DuckLake (the spec/impl at
``~/references/ducklake``) and Iceberg (where DuckLake is thin):

- ``data_table_files``: every parquet (data file or delete file) is a
  row here. Active at snapshot S iff
  ``begin_transaction_id <= S AND (end_transaction_id IS NULL OR
  end_transaction_id > S)``. Mirrors DuckLake's ``ducklake_data_file``
  shape (``begin_snapshot``/``end_snapshot``/``file_order``/
  ``row_id_start``).

- ``data_table_stats``: one row per DataTable holding rolling counters
  (``record_count``, ``next_row_id``, ``total_size_bytes``). Mirrors
  DuckLake's ``ducklake_table_stats``. Update once per commit; gives
  cheap cardinality + safe row-id allocation across appends without a
  per-table sequence generator.

- ``content`` discriminator: ``"data"`` (the rows themselves) or
  ``"delete"`` (Iceberg-style position-delete vector pointing at rows
  in another data file). Phase H will start writing delete rows; Phase
  G only writes ``"data"`` but the column is here so a future migration
  doesn't need to touch the schema.

- ``equality_ids`` (nullable JSONB): Iceberg's optional column-id list
  for equality deletes. Reserved for a future merge-on-read upgrade
  past Phase H's copy-on-write upserts; unused today, present so the
  schema is forward-compatible.

Backfill: every existing ``data_table_transactions`` row maps 1-to-1
to a ``data_table_files`` row (since today's snapshots are
single-file). The backfill walks every transaction, creates the
matching file row, and sets ``data_table_stats`` rolling counters
from the latest snapshot per table. Idempotent — re-running is a
no-op.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0167"
down_revision: Union[str, None] = "0166"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_table(table: str) -> bool:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    return inspector.has_table(table)


def upgrade() -> None:
    if not _has_table("data_table_files"):
        op.create_table(
            "data_table_files",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.text("now()"),
            ),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.text("now()"),
            ),
            sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
            sa.Column(
                "datatable_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey("data_tables.id", ondelete="CASCADE"),
                nullable=False,
            ),
            # ``"data"`` for row-bearing parquets, ``"delete"`` for
            # Iceberg-style position-delete vectors. Length 16 for
            # forward-compatibility with future content kinds.
            sa.Column("content", sa.String(length=16), nullable=False),
            sa.Column("parquet_object_key", sa.String(length=512), nullable=False),
            sa.Column("row_count", sa.BigInteger, nullable=False, server_default="0"),
            sa.Column("size_bytes", sa.BigInteger, nullable=False, server_default="0"),
            # Inclusive-on-begin, exclusive-on-end. Active at txn S
            # iff begin_tx <= S and (end_tx is null or end_tx > S).
            sa.Column(
                "begin_transaction_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey("data_table_transactions.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "end_transaction_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey("data_table_transactions.id", ondelete="SET NULL"),
                nullable=True,
            ),
            # Total order across all files in a transaction; used by
            # the read planner to merge files deterministically.
            sa.Column("file_order", sa.BigInteger, nullable=False, server_default="0"),
            # First row id contained in this file. Combined with
            # ``data_table_stats.next_row_id`` lets us assign
            # collision-free row identifiers across appends without a
            # per-table Postgres sequence.
            sa.Column("row_id_start", sa.BigInteger, nullable=False, server_default="0"),
            # Iceberg-flavoured optional list of column ids this file's
            # rows are keyed on. NULL for data files; populated for
            # equality-delete files (Phase H+).
            sa.Column(
                "equality_ids",
                postgresql.JSONB(),
                nullable=True,
            ),
            # JSON column for forward-compat fields (statistics,
            # bloom-filter pointers) without future schema churn.
            sa.Column(
                "metadata_json",
                postgresql.JSONB(),
                nullable=False,
                server_default=sa.text("'{}'::jsonb"),
            ),
        )
        # Hot lookup: "list active files for table T at snapshot S"
        # — this index covers the exists-AND-not-superseded predicate.
        op.create_index(
            "ix_data_table_files_active",
            "data_table_files",
            ["datatable_id", "begin_transaction_id", "end_transaction_id"],
        )
        op.create_index(
            "ix_data_table_files_datatable_id",
            "data_table_files",
            ["datatable_id"],
        )
        op.create_index(
            "ix_data_table_files_tenant_id",
            "data_table_files",
            ["tenant_id"],
        )
        op.create_check_constraint(
            "ck_data_table_files_content",
            "data_table_files",
            "content IN ('data', 'delete')",
        )

    if not _has_table("data_table_stats"):
        op.create_table(
            "data_table_stats",
            sa.Column(
                "datatable_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey("data_tables.id", ondelete="CASCADE"),
                primary_key=True,
            ),
            sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.text("now()"),
            ),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.text("now()"),
            ),
            # Rolling sum of active rows. Updated atomically with each
            # commit (snapshot replaces; append adds; upsert/delete
            # subtracts the deleted count). Cheap cardinality.
            sa.Column("record_count", sa.BigInteger, nullable=False, server_default="0"),
            # Monotonic counter for assigning ``row_id_start`` to the
            # next file. Never decremented; survives compaction.
            sa.Column("next_row_id", sa.BigInteger, nullable=False, server_default="0"),
            # Sum of active file sizes. Drives the compaction trigger
            # ("rewrite when total bytes split across N+ files").
            sa.Column("total_size_bytes", sa.BigInteger, nullable=False, server_default="0"),
            # Number of currently-active files (no end_transaction_id).
            # The other compaction trigger ("rewrite when active file
            # count exceeds threshold").
            sa.Column("active_file_count", sa.Integer, nullable=False, server_default="0"),
        )
        op.create_index(
            "ix_data_table_stats_tenant_id",
            "data_table_stats",
            ["tenant_id"],
        )

    # Backfill: every existing transaction maps to one data file with
    # the same parquet_object_key. The transaction that wrote it is
    # both the begin and the end-of-active-window when superseded.
    # Idempotent: ON CONFLICT DO NOTHING + the double-NOT-EXISTS
    # guard so a re-run on a partly-backfilled DB is a no-op.
    bind = op.get_bind()

    # 1. Synthesize file rows from existing transactions if not present.
    bind.execute(
        sa.text(
            """
            INSERT INTO data_table_files (
                id, created_at, updated_at, tenant_id, datatable_id,
                content, parquet_object_key, row_count, size_bytes,
                begin_transaction_id, end_transaction_id, file_order,
                row_id_start, equality_ids, metadata_json
            )
            SELECT
                gen_random_uuid(),
                now(),
                now(),
                t.tenant_id,
                t.datatable_id,
                'data',
                t.parquet_object_key,
                t.row_count,
                0,
                t.id,
                NULL,  -- never closed; reads against historical txns
                       -- still see this file because of the window
                       -- semantics. Phase G's read path treats every
                       -- pre-migration file as "live" since each is
                       -- a full snapshot, then closes them on the
                       -- next snapshot commit.
                0,
                0,
                NULL,
                jsonb_build_object('backfilled_at', now())
            FROM data_table_transactions t
            WHERE NOT EXISTS (
                SELECT 1 FROM data_table_files f
                WHERE f.begin_transaction_id = t.id
            )
            """
        )
    )

    # 2. Pre-PR-G snapshots are full-table; the LATEST snapshot per
    # datatable supersedes everything before it. Walk per datatable
    # and close every non-latest file's end_transaction_id to the
    # next-newer transaction's id.
    bind.execute(
        sa.text(
            """
            WITH ordered AS (
                SELECT
                    f.id AS file_id,
                    f.datatable_id,
                    t.committed_at,
                    LEAD(t.id) OVER (
                        PARTITION BY f.datatable_id
                        ORDER BY t.committed_at
                    ) AS next_tx_id
                FROM data_table_files f
                JOIN data_table_transactions t
                  ON t.id = f.begin_transaction_id
                WHERE f.end_transaction_id IS NULL
                  AND f.metadata_json ? 'backfilled_at'
            )
            UPDATE data_table_files f
            SET end_transaction_id = o.next_tx_id,
                updated_at = now()
            FROM ordered o
            WHERE f.id = o.file_id
              AND o.next_tx_id IS NOT NULL
            """
        )
    )

    # 3. Seed data_table_stats from the latest active file per
    # datatable. record_count = sum of currently-active file row
    # counts (one full snapshot, post-step-2). next_row_id starts
    # past it.
    bind.execute(
        sa.text(
            """
            INSERT INTO data_table_stats (
                datatable_id, tenant_id, created_at, updated_at,
                record_count, next_row_id, total_size_bytes,
                active_file_count
            )
            SELECT
                dt.id,
                dt.tenant_id,
                now(),
                now(),
                COALESCE((
                    SELECT SUM(f.row_count)::BIGINT FROM data_table_files f
                    WHERE f.datatable_id = dt.id
                      AND f.end_transaction_id IS NULL
                ), 0),
                COALESCE((
                    SELECT SUM(f.row_count)::BIGINT FROM data_table_files f
                    WHERE f.datatable_id = dt.id
                      AND f.end_transaction_id IS NULL
                ), 0),
                0,
                COALESCE((
                    SELECT COUNT(*)::INT FROM data_table_files f
                    WHERE f.datatable_id = dt.id
                      AND f.end_transaction_id IS NULL
                ), 0)
            FROM data_tables dt
            WHERE NOT EXISTS (
                SELECT 1 FROM data_table_stats s WHERE s.datatable_id = dt.id
            )
            """
        )
    )


def downgrade() -> None:
    if _has_table("data_table_stats"):
        op.drop_table("data_table_stats")
    if _has_table("data_table_files"):
        op.drop_table("data_table_files")
