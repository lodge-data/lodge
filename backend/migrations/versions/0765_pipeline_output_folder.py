"""A pipeline may name the shared Library folder its outputs land in.

Unset keeps the default: outputs land in the folder that holds the pipeline.
Trashing a folder never deletes it, and purging one clears the choice.
"""

import sqlalchemy as sa
from alembic import op

from backend.migrations.concurrent_indexes import (
    drop_index_concurrently,
    ensure_index_concurrently,
)
from backend.migrations.lock_retry import execute_with_lock_retries

revision = "0765"
down_revision = "0764"
branch_labels = None
depends_on = None

_INDEX = "ix_managed_pipeline_definitions_output_folder_id"
_BOUNDED = "SET LOCAL lock_timeout='250ms'; SET LOCAL statement_timeout='5s'; "


def upgrade() -> None:
    execute_with_lock_retries(
        op,
        [
            _BOUNDED + "ALTER TABLE public.managed_pipeline_definitions "
            "ADD COLUMN IF NOT EXISTS output_folder_id uuid",
            _BOUNDED + "DO $fk$ BEGIN "
            "IF NOT EXISTS (SELECT 1 FROM pg_constraint "
            "WHERE conname = 'fk_managed_pipeline_definitions_output_folder') THEN "
            "ALTER TABLE public.managed_pipeline_definitions "
            "ADD CONSTRAINT fk_managed_pipeline_definitions_output_folder "
            "FOREIGN KEY (output_folder_id) REFERENCES public.asset_folders(id) "
            "ON DELETE SET NULL NOT VALID; END IF; END $fk$",
            _BOUNDED + "ALTER TABLE public.managed_pipeline_definitions "
            "VALIDATE CONSTRAINT fk_managed_pipeline_definitions_output_folder",
        ],
    )
    # A purged folder clears its pipelines without scanning every definition.
    ensure_index_concurrently(
        op,
        index_name=_INDEX,
        table_name="managed_pipeline_definitions",
        columns=["output_folder_id"],
        where=sa.text("output_folder_id IS NOT NULL"),
        expected_fragments=("using btree (output_folder_id)", "output_folder_id is not null"),
    )


def downgrade() -> None:
    drop_index_concurrently(op, _INDEX)
    execute_with_lock_retries(
        op,
        [
            _BOUNDED + "ALTER TABLE public.managed_pipeline_definitions "
            "DROP COLUMN IF EXISTS output_folder_id"
        ],
    )
