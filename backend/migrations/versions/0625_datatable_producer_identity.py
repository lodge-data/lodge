"""Record which Lodge surface produced each DataTable.

Replacing a table's rows (an upload replace, a pipeline node's re-run) must
only touch tables that surface created. Filenames and display names are
caller-controlled, so the producer is recorded server-side instead:
``producer_kind`` (``upload`` or ``pipeline_function``) and, for pipeline
outputs, ``producer_ref`` (``<definition_id>:<node_key>``).

Both columns are nullable with no default, a catalog-only change. Existing
rows are backfilled from durable evidence only:

1. ``upload``: tables a completed ``datatable_upload`` ingestion job reports
   in ``result_details.datatable_id`` that are neither connector tables nor a
   transform's output, plus branch working copies of them
   (``project_branch_changes`` maps the copy to its Main table);
2. ``pipeline_function``: tables still unstamped whose ``source_filename`` is
   the ``<node_key>.json`` stamp inline function outputs write, and that
   appear in that same node's recorded ``output_assets``.

Anything else stays NULL, which denies both kinds of replacement. Each step is
its own short transaction (``execute_with_lock_retries``); the backfill
updates only matching rows.

Revision ID: 0625
Revises: 0624
"""

from __future__ import annotations

from alembic import op

from backend.migrations.lock_retry import execute_with_lock_retries

revision = "0625"
down_revision = "0624"
branch_labels = None
depends_on = None

_BACKFILL_UPLOADS = """
    UPDATE data_tables AS dt
    SET producer_kind = 'upload'
    FROM ingestion_jobs AS job
    WHERE job.job_type = 'datatable_upload'
      AND job.status = 'complete'
      AND job.result_details ->> 'datatable_id' = dt.id::text
      AND dt.producer_kind IS NULL
      AND dt.connector_config_id IS NULL
      AND NOT EXISTS (SELECT 1 FROM transforms AS t WHERE t.output_asset_id = dt.id)
"""

_BACKFILL_UPLOAD_BRANCH_COPIES = """
    UPDATE data_tables AS copy
    SET producer_kind = 'upload'
    FROM project_branch_changes AS change
    JOIN data_tables AS main ON main.id = change.logical_resource_id
    WHERE change.resource_kind = 'datatable'
      AND change.resource_id = copy.id
      AND copy.id <> main.id
      AND main.producer_kind = 'upload'
      AND copy.producer_kind IS NULL
      AND copy.connector_config_id IS NULL
"""

_BACKFILL_FUNCTION_OUTPUTS = """
    UPDATE data_tables AS dt
    SET producer_kind = 'pipeline_function',
        producer_ref = node.definition_id::text || ':' || node.node_key
    FROM managed_pipeline_run_nodes AS node
    WHERE dt.producer_kind IS NULL
      AND dt.connector_config_id IS NULL
      AND dt.project_id = node.project_id
      AND dt.source_filename = node.node_key || '.json'
      AND node.output_assets @> jsonb_build_array(
            jsonb_build_object('asset_kind', 'datatable', 'asset_id', dt.id::text)
          )
"""


def upgrade() -> None:
    execute_with_lock_retries(
        op,
        [
            "ALTER TABLE data_tables ADD COLUMN IF NOT EXISTS producer_kind varchar(32), "
            "ADD COLUMN IF NOT EXISTS producer_ref varchar(256)",
            _BACKFILL_UPLOADS,
            _BACKFILL_UPLOAD_BRANCH_COPIES,
            _BACKFILL_FUNCTION_OUTPUTS,
        ],
    )


def downgrade() -> None:
    execute_with_lock_retries(
        op,
        [
            "ALTER TABLE data_tables DROP COLUMN IF EXISTS producer_ref, "
            "DROP COLUMN IF EXISTS producer_kind"
        ],
    )
