"""Backfill a materialization checkpoint for already-ingested DataTables.

Transform outputs have always emitted an ``asset_materializations`` row;
ingested DataTables never did. Downstream consumers that bind themselves to
the source snapshot they read -- ``start_tabular_materialization_projection``
fills ``source_materialization_id`` from the latest DataTable
materialization, and the ``asset_boundary`` projection proof then requires it
-- had nothing to bind to, so that proof failed for every projection off an
uploaded table.

The ingest path now emits one, but tables ingested before that fix would stay
unbindable until their next re-upload, which for a finished import never
comes. This records the checkpoint that ingest should have written, for live
DataTables that have a committed transaction and no materialization yet.

This asserts something already true (the table was materialized -- its rows
and live transaction exist), it does not invent history. Rows carry
``"backfilled": true`` so the lineage stream stays honest about where the
event came from, and ``emitted_at`` uses the table's own ``updated_at``
rather than the migration clock so freshness ordering is not distorted.

Revision ID: 0385
Revises: 0384
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0385"
down_revision = "0384"
branch_labels = None
depends_on = None

# Marker on every row this migration writes, so the rows are identifiable
# for the downgrade and distinguishable from genuine ingest events.
_BACKFILL_MARKER = "datatable_materialization_backfill_0385"


def upgrade() -> None:
    op.execute(
        sa.text(
            """
            INSERT INTO asset_materializations
                (id, tenant_id, asset_kind, asset_id, run_id,
                 emitted_at, metadata_json, created_at, updated_at)
            SELECT
                gen_random_uuid(),
                p.tenant_id,
                'datatable',
                dt.id,
                NULL,
                COALESCE(dt.updated_at, dt.created_at, now()),
                jsonb_build_object(
                    'materialization_role', 'ingest_output',
                    'label', 'backfill',
                    'backfilled', true,
                    'backfill_revision', :marker,
                    'transaction_id', dt.live_transaction_id::text,
                    'row_count', dt.row_count
                ),
                now(),
                now()
            FROM data_tables AS dt
            JOIN projects AS p ON p.id = dt.project_id
            WHERE dt.archived_at IS NULL
              AND dt.live_transaction_id IS NOT NULL
              -- The runtime derives an event's tenant from the asset's
              -- project and refuses tenantless lineage outright, so a row
              -- written here with a NULL tenant would be one the runtime
              -- would have rejected -- and invisible to the tenant-scoped
              -- lookup that reads it, while still satisfying the NOT EXISTS
              -- guard below, so a re-run could never repair it.
              AND p.tenant_id IS NOT NULL
              AND NOT EXISTS (
                  SELECT 1
                  FROM asset_materializations AS am
                  WHERE am.asset_kind = 'datatable'
                    AND am.asset_id = dt.id
              )
            """
        ).bindparams(marker=_BACKFILL_MARKER)
    )


def downgrade() -> None:
    op.execute(
        sa.text(
            """
            DELETE FROM asset_materializations
            WHERE asset_kind = 'datatable'
              AND metadata_json ->> 'backfill_revision' = :marker
            """
        ).bindparams(marker=_BACKFILL_MARKER)
    )
