"""Writers share a project's table-storage lock; only cleanup takes it alone.

See ``sql/0772_table_storage_shared_writer_lock.sql``. The two cleanup
functions from 0716 are recreated with the exclusive lock, derived from their
0716 text so their bodies cannot drift from the original.
"""

from pathlib import Path

from alembic import op

revision = "0772"
down_revision = "0771"
branch_labels = None
depends_on = None

_SQL = Path(__file__).parents[1] / "sql"
_CLEANUP_FUNCTIONS = ("lodge_claim_project_table_storage", "lodge_finish_project_table_storage")


def _cleanup_function(name: str, lock: str) -> str:
    source = (_SQL / "0716_table_storage_cleanup.sql").read_text()
    start = source.index(f"CREATE FUNCTION {name}(")
    end = source.index("$fn$;", start) + len("$fn$;")
    body = source[start:end].replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION", 1)
    if "lodge_private.table_storage_lock(" not in body:
        raise RuntimeError(f"{name} no longer takes the table-storage lock")
    return body.replace("lodge_private.table_storage_lock(", f"lodge_private.{lock}(")


def upgrade() -> None:
    op.execute((_SQL / "0772_table_storage_shared_writer_lock.sql").read_text())
    for name in _CLEANUP_FUNCTIONS:
        op.execute(_cleanup_function(name, "table_storage_cleanup_lock"))


def downgrade() -> None:
    for name in _CLEANUP_FUNCTIONS:
        op.execute(_cleanup_function(name, "table_storage_lock"))
    op.execute(
        "CREATE OR REPLACE FUNCTION lodge_private.table_storage_lock(p_project uuid) "
        "RETURNS void LANGUAGE sql VOLATILE SET search_path=pg_catalog,public,pg_temp AS $fn$ "
        "SELECT pg_advisory_xact_lock(hashtextextended('table-storage:'||p_project::text,1963)) "
        "$fn$"
    )
    op.execute("DROP FUNCTION lodge_private.table_storage_cleanup_lock(uuid)")
