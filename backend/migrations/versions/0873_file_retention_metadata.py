"""Keep file retention references stable across interval and size updates."""

from alembic import op
from sqlalchemy import text

from backend.migrations.tenant_access_patches import Edit, apply

revision = "0873_file_retention_metadata"
down_revision = "0872_empty_storage_capture"
branch_labels = None
depends_on = None

_SIGNATURE = "lodge_private.table_storage_source_changed()"
_CAPTURE = (
    "        PERFORM lodge_private.table_storage_capture("
    "project,tenant,TG_TABLE_NAME,source,saved);"
)
_GUARDED = """        -- Live intervals and file sizes do not change storage references.
        -- Revision captures below still run because their visibility uses that interval.
        IF TG_OP <> 'UPDATE' OR TG_TABLE_NAME <> 'data_table_files' OR
            (saved - ARRAY['updated_at','end_transaction_id','size_bytes','row_count'])
                IS DISTINCT FROM
            (to_jsonb(OLD) - ARRAY['updated_at','end_transaction_id','size_bytes','row_count']) THEN
            PERFORM lodge_private.table_storage_capture(project,tenant,TG_TABLE_NAME,source,saved);
        END IF;"""


def _rewrite(forward: bool) -> None:
    connection = op.get_bind()
    definition = connection.scalar(
        text("SELECT pg_get_functiondef(CAST(:signature AS regprocedure))"),
        {"signature": _SIGNATURE},
    )
    if forward and _GUARDED in definition:
        return
    edit = Edit(_CAPTURE, _GUARDED) if forward else Edit(_GUARDED, _CAPTURE)
    connection.execute(text(apply(_SIGNATURE, definition, (edit,))))


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    _rewrite(True)


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    _rewrite(False)
