"""A table's history version does not retain every object its table owns.

A datatable snapshot names its own table in ``snapshot.datatable_id``. Storage
capture read that as a dependency and referenced every active object the table
had ever owned, one ``table_storage_reference`` call each. Every rebuild adds an
object, so each new version did more work than the last: a table with tens
of thousands of objects spent minutes inside its version ``INSERT``. That insert runs
after ``lodge_history_operation_capture`` has taken the project access fence, so
every access writer and governed read in the project waited behind it, and
operation runs timed out waiting for the fence.

A datatable version restores metadata only (``restore_datatable_metadata``).
Its own table id is owner identity, as 0891 decided for a transaction's
``datatable_id``, and its sample rows are customer values: a sample column
named ``transaction_id`` must not pin a transaction's files. Capture drops both
from a datatable version. A storage key the snapshot names explicitly, such as
a saved revision's ``live_transaction_id`` or ``archived_parquet_key``, still
pins exactly that storage. References earlier versions already hold are kept:
releasing them would let storage cleanup remove objects, which is a separate
retention decision.
"""

from alembic import op
from sqlalchemy import text

from backend.migrations.tenant_access_patches import Edit, apply

revision = "0958_table_version_storage_pins"
down_revision = "0957_source_writeback"
branch_labels = None
depends_on = None

_SIGNATURE = "lodge_private.table_storage_capture(uuid,uuid,text,uuid,jsonb)"
_ANCHOR = "    IF p_relation='ontology_operation_input_snapshots' AND"
_TABLE_VERSION = """    IF p_relation='asset_versions' AND p_payload->>'asset_kind'='datatable' THEN
        -- Its own table id is identity and its sample rows are customer values.
        p_payload:=p_payload #- '{snapshot,datatable_id}' #- '{snapshot,sample_rows}';
    END IF;
"""


def _rewrite(forward: bool) -> None:
    connection = op.get_bind()
    definition = connection.scalar(
        text("SELECT pg_get_functiondef(CAST(:signature AS regprocedure))"),
        {"signature": _SIGNATURE},
    )
    if forward and _TABLE_VERSION in definition:
        return
    edit = Edit(_ANCHOR, _TABLE_VERSION + _ANCHOR) if forward else Edit(_TABLE_VERSION, "")
    connection.execute(text(apply(_SIGNATURE, definition, (edit,))))


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    _rewrite(True)


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    _rewrite(False)
