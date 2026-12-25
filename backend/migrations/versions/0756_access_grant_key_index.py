"""Bound key-based access checks without changing access-policy predicates."""

from alembic import op

from backend.core.db.migration_timeouts import bounded_concurrent_migration_ddl

revision = "0756"
down_revision = "0755"
branch_labels = None
depends_on = None

_INDEX = "ix_access_principal_grants_key"


def upgrade() -> None:
    # This small index is transactional: an old writer defers the migration
    # promptly instead of a concurrent build waiting on its old snapshot.
    with bounded_concurrent_migration_ddl(
        op.get_bind(), lock_timeout_ms=250, statement_timeout_ms=5_000
    ):
        op.create_index(
            _INDEX,
            "access_principal_grants",
            ["project_id", "key_id", "principal_kind", "principal_id"],
        )


def downgrade() -> None:
    with bounded_concurrent_migration_ddl(
        op.get_bind(), lock_timeout_ms=250, statement_timeout_ms=5_000
    ):
        op.drop_index(_INDEX, table_name="access_principal_grants")
