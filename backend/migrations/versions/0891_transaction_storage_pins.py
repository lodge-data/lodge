"""A table transaction retains its own storage references, not every object in its table."""

from alembic import op
from sqlalchemy import text

from backend.migrations.tenant_access_patches import Edit, apply

revision = "0891_transaction_storage_pins"
down_revision = "0890_access_source_trust"
branch_labels = None
depends_on = None

_SIGNATURE = "lodge_private.table_storage_capture(uuid,uuid,text,uuid,jsonb)"
_OLD = "    IF p_relation='data_table_files' THEN\n"
# A commit row names its table in datatable_id; as a dependency that pinned every
# object the table owns. Its own parquet and delta keys stay explicit references.
_NEW = "    IF p_relation IN ('data_table_files','data_table_transactions') THEN\n"


def _rewrite(forward: bool) -> None:
    connection = op.get_bind()
    definition = connection.scalar(
        text("SELECT pg_get_functiondef(CAST(:signature AS regprocedure))"),
        {"signature": _SIGNATURE},
    )
    if forward and _NEW in definition:
        return
    edit = Edit(_OLD, _NEW) if forward else Edit(_NEW, _OLD)
    connection.execute(text(apply(_SIGNATURE, definition, (edit,))))


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    _rewrite(True)


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    _rewrite(False)
