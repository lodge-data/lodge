"""Skip retention bookkeeping when neither new nor retained references exist."""

from alembic import op
from sqlalchemy import text

from backend.migrations.tenant_access_patches import Edit, apply

revision = "0872_empty_storage_capture"
down_revision = "0871_history_refresh_noop"
branch_labels = None
depends_on = None

_SIGNATURE = "lodge_private.table_storage_capture(uuid,uuid,text,uuid,jsonb)"
_ANCHOR = "    -- Lock the old and new ownership domains before replacing any references."
_FAST = """    IF NOT (p_relation='data_tables' AND p_payload->>'storage_format'='iceberg')
        AND NOT EXISTS (SELECT 1 FROM lodge_private.table_storage_tokens(p_payload)
            WHERE field_name IN ('parquetobjectkey','archivedparquetkey','deltaobjectkey',
                'datatableid','transactionid','livetransactionid','sourcetransactionid',
                'headtransactionid','transactionids'))
        AND NOT EXISTS (SELECT 1 FROM lodge_private.table_storage_references
            WHERE source_relation=p_relation AND source_id=p_source)
        AND NOT EXISTS (SELECT 1 FROM lodge_private.table_storage_revision_references
            WHERE source_relation=p_relation AND source_id=p_source) THEN
        RETURN;
    END IF;
"""


def _rewrite(forward: bool) -> None:
    connection = op.get_bind()
    definition = connection.scalar(
        text("SELECT pg_get_functiondef(CAST(:signature AS regprocedure))"),
        {"signature": _SIGNATURE},
    )
    old, new = _ANCHOR, _FAST + _ANCHOR
    if forward and new in definition:
        return
    edit = Edit(old, new) if forward else Edit(new, old)
    connection.execute(text(apply(_SIGNATURE, definition, (edit,))))


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    _rewrite(True)


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    _rewrite(False)
