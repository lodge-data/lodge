"""Index relationship policy existence without changing the read fence."""

from alembic import op
from sqlalchemy import text

revision = "0665"
down_revision = "0664"
branch_labels = None
depends_on = None

_INDEXES = {
    "ix_entity_relationships_policy_carrier_project": "(project_id) WHERE has_policy_carrier",
}


def upgrade() -> None:
    from backend.migrations.legacy_relationship_policy_flag import (
        POLICY_FLAG_FUNCTION,
        POLICY_FLAG_TRIGGER,
    )

    # A constant default avoids rewriting millions of ordinary relationships.
    # Install the trigger and backfill existing carriers in the same transaction
    # so no reader can observe an incorrect flag. Bound waiting and scan time.
    op.execute("SET LOCAL statement_timeout = '60s'")
    op.execute(
        "ALTER TABLE entity_relationships ADD COLUMN IF NOT EXISTS "
        "has_policy_carrier boolean NOT NULL DEFAULT false"
    )
    op.execute(POLICY_FLAG_FUNCTION)
    op.execute(POLICY_FLAG_TRIGGER)
    constraint_exists = (
        op.get_bind()
        .execute(
            text(
                "SELECT EXISTS(SELECT 1 FROM pg_constraint "
                "WHERE conrelid = 'entity_relationships'::regclass "
                "AND conname = 'ck_entity_relationships_policy_carrier')"
            )
        )
        .scalar_one()
    )
    if not constraint_exists:
        op.execute(
            "ALTER TABLE entity_relationships ADD CONSTRAINT "
            "ck_entity_relationships_policy_carrier CHECK "
            "(has_policy_carrier = ((properties -> '__lodge_policy__') IS NOT NULL)) NOT VALID"
        )
    op.execute(
        "UPDATE entity_relationships SET has_policy_carrier = true "
        "WHERE (properties -> '__lodge_policy__') IS NOT NULL AND NOT has_policy_carrier"
    )
    with op.get_context().autocommit_block():
        # Validation allows ordinary reads/writes. The check also fails closed
        # if an operator disables the stamping trigger during maintenance.
        op.execute(
            "ALTER TABLE entity_relationships VALIDATE CONSTRAINT "
            "ck_entity_relationships_policy_carrier"
        )
        for name, definition in _INDEXES.items():
            valid = (
                op.get_bind()
                .execute(
                    text(
                        "SELECT i.indisvalid FROM pg_index i "
                        "JOIN pg_class c ON c.oid = i.indexrelid "
                        "JOIN pg_namespace n ON n.oid = c.relnamespace "
                        "WHERE n.nspname = current_schema() AND c.relname = :name"
                    ),
                    {"name": name},
                )
                .scalar_one_or_none()
            )
            # A cancelled concurrent build leaves an invalid index behind.
            if valid is False:
                op.execute(f"DROP INDEX CONCURRENTLY {name}")
            op.execute(
                f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {name} "
                f"ON entity_relationships {definition}"
            )
        # Real boolean statistics prevent an optimistic sequential scan when
        # no relationships carry policies.
        op.execute("ANALYZE entity_relationships")


def downgrade() -> None:
    with op.get_context().autocommit_block():
        for name in reversed(_INDEXES):
            op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {name}")
    op.execute("DROP TRIGGER stamp_relationship_policy_flag ON entity_relationships")
    op.execute("DROP FUNCTION stamp_relationship_policy_flag()")
    op.execute("ALTER TABLE entity_relationships DROP COLUMN has_policy_carrier")
