"""A classified record stays visible under its last classification while it is re-checked.

Superseding a mapping that a classification approval pinned withdrew the
approval, and the trigger held every record the approval's rules had
classified, thousands of entities at once in a large project. Each record
stayed hidden until the access worker re-checked it, so the project read as
empty meanwhile. The hold also ran inside the
request that saved the mapping, under the project's access lock.

Withdrawing an approval now only queues the re-checks. New records, and
records whose rule inputs change, are still held until they are classified.

Revision ID: 0883_keep_prior_visibility
Revises: 0882_access_record_hold_instance
"""

from pathlib import Path

from alembic import op

revision = "0883_keep_prior_visibility"
down_revision = "0882_access_record_hold_instance"
branch_labels = None
depends_on = None

_SQL = Path(__file__).parents[1] / "sql"


def _function(file: str, header: str) -> str:
    """The function a SQL file defines under `header`."""
    source = (_SQL / file).read_text()
    begin = source.index(header)
    end = source.index("$fn$;", begin) + len("$fn$;")
    return source[begin:end]


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute((_SQL / "0883_keep_prior_visibility.sql").read_text())


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(
        _function(
            "0880_classification_hold_batch.sql",
            "CREATE OR REPLACE FUNCTION lodge_private.invalidate_classification_approvals(",
        )
    )
