"""Drop the ontology schema reference columns that nothing reads any more.

Cross-project reads go through the owning project's Main, so a schema
no longer lists the library types it borrows. An earlier release unmapped the columns and
left them in place for the rolling deploy; this is the contract half.
"""

from alembic import op

from backend.migrations.lock_retry import execute_with_lock_retries

revision = "0814"
down_revision = "0813"
branch_labels = None
depends_on = None

_COLUMNS = ("referenced_entity_type_ids", "referenced_relationship_type_ids")


def upgrade() -> None:
    execute_with_lock_retries(
        op,
        [
            "ALTER TABLE ontology_schemas "
            + ", ".join(f"DROP COLUMN IF EXISTS {column}" for column in _COLUMNS)
        ],
    )


def downgrade() -> None:
    execute_with_lock_retries(
        op,
        [
            "ALTER TABLE ontology_schemas "
            + ", ".join(
                f"ADD COLUMN IF NOT EXISTS {column} jsonb NOT NULL DEFAULT '[]'::jsonb"
                for column in _COLUMNS
            )
        ],
    )
