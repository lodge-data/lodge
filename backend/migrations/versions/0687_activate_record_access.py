"""Activate record enforcement after all serving runtimes have converged."""

from importlib import import_module

import sqlalchemy as sa
from alembic import op

revision = "0687"
down_revision = "0686"
branch_labels = None
depends_on = None
requires_runtime_convergence = True

_RECORDS = import_module("backend.migrations.versions.0680a_record_access_policies")
_SHARED = import_module("backend.migrations.versions.0682_lineage_and_summary_access")


def _vector_tables() -> list[str]:
    return list(
        op.get_bind().execute(sa.text("SELECT table_name FROM vector_access_collections")).scalars()
    )


def upgrade() -> None:
    _RECORDS.install_policies(op)
    _SHARED.install_policies(op)
    for table in _vector_tables():
        quoted = op.get_bind().dialect.identifier_preparer.quote(table)
        op.execute(f"ALTER TABLE {quoted} ENABLE ROW LEVEL SECURITY")


def downgrade() -> None:
    op.execute("LOCK TABLE access_tuples IN SHARE MODE")
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT 1 FROM access_tuples)")):
        raise RuntimeError("cannot deactivate record enforcement while access tuples exist")
    for table in _vector_tables():
        quoted = op.get_bind().dialect.identifier_preparer.quote(table)
        op.execute(f"ALTER TABLE {quoted} DISABLE ROW LEVEL SECURITY")
    for table in _RECORDS._TABLES:
        op.execute(f"DROP POLICY lodge_record_access ON {table}")
    for table in _SHARED._SHARED:
        op.execute(f"DROP POLICY lodge_shared_summary_access ON {table}")
    op.execute("DROP POLICY lodge_endpoint_access ON asset_edges")
