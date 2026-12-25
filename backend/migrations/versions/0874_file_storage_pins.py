"""A physical file retains its storage references, not every object in its table."""

from alembic import op
from sqlalchemy import text

from backend.migrations.tenant_access_patches import Edit, apply

revision = "0874_file_storage_pins"
down_revision = "0873_file_retention_metadata"
branch_labels = None
depends_on = None

_SIGNATURE = "lodge_private.table_storage_capture(uuid,uuid,text,uuid,jsonb)"
_ANCHOR = "    IF p_project IS NULL THEN RETURN; END IF;"
_FILE = """
    IF p_relation='data_table_files' THEN
        -- This column identifies the owner, not a dependency on every sibling file.
        -- table_storage_reference records ownership from the physical source row.
        -- Explicit references inside metadata remain part of the captured payload.
        p_payload:=p_payload - 'datatable_id';
    END IF;"""


def _rewrite(forward: bool) -> None:
    connection = op.get_bind()
    definition = connection.scalar(
        text("SELECT pg_get_functiondef(CAST(:signature AS regprocedure))"),
        {"signature": _SIGNATURE},
    )
    old, new = _ANCHOR, _ANCHOR + _FILE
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
