"""Keep the human-decision index usable with tenant row security.

Revision ID: 0826
Revises: 0825
"""

from alembic import op

revision = "0826"
down_revision = "0825"
branch_labels = None
depends_on = None

_INDEX = "ix_entity_resolution_decision_human_pair"
_REPLACEMENT = "ix_entity_resolution_decision_human_pair_replacement"
_PREVIOUS = "ix_entity_resolution_decision_human_pair_previous"
_OLD_PREDICATE = (
    "status IN ('accepted', 'rejected') AND protected IS TRUE "
    "AND resolution_disposition IS DISTINCT FROM 'auto_applied'"
)
_NEW_PREDICATE = (
    "(status = 'accepted' OR status = 'rejected') AND protected IS TRUE "
    "AND resolution_disposition IS DISTINCT FROM 'auto_applied'"
)


def _replace(predicate: str) -> None:
    # Build before swapping indexes so normal writes continue during the scan.
    # The two renames are one transaction, even though concurrent index DDL
    # requires autocommit. A retry can safely discard either leftover index.
    with op.get_context().autocommit_block():
        op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {_PREVIOUS}")
        op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {_REPLACEMENT}")
        op.execute(
            f"CREATE INDEX CONCURRENTLY {_REPLACEMENT} "
            f"ON entity_resolution_decisions (project_id, pair_key) WHERE {predicate}"
        )
        op.execute(
            "DO $migration$ BEGIN "
            f"ALTER INDEX {_INDEX} RENAME TO {_PREVIOUS}; "
            f"ALTER INDEX {_REPLACEMENT} RENAME TO {_INDEX}; "
            "END $migration$"
        )
        op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {_PREVIOUS}")


def upgrade() -> None:
    _replace(_NEW_PREDICATE)


def downgrade() -> None:
    _replace(_OLD_PREDICATE)
