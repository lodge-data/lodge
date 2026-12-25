"""Keep cached access predicates on exact dimension and key lookups."""

from pathlib import Path

from alembic import op

from backend.core.db.migration_timeouts import bounded_concurrent_migration_ddl

revision = "0757"
down_revision = "0756"
branch_labels = None
depends_on = None

_SQL = Path(__file__).parents[1] / "sql"


def upgrade() -> None:
    with bounded_concurrent_migration_ddl(
        op.get_bind(), lock_timeout_ms=250, statement_timeout_ms=5_000
    ):
        op.execute((_SQL / "0757_access_grant_membership.sql").read_text())


def downgrade() -> None:
    original = (_SQL / "0679a_data_access_tuples.sql").read_text()
    with bounded_concurrent_migration_ddl(
        op.get_bind(), lock_timeout_ms=250, statement_timeout_ms=5_000
    ):
        for name, source_name in (
            ("lodge_private.tuple_allows", "lodge_private.tuple_allows"),
            ("public.lodge_access_changed", "lodge_access_changed"),
        ):
            body = original.split(f"CREATE FUNCTION {source_name}(", 1)[1]
            definition = f"CREATE OR REPLACE FUNCTION {name}("
            definition += body.split("$fn$;", 1)[0] + "$fn$;"
            op.execute(definition)
