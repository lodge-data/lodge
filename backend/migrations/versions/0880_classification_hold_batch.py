"""Withdrawing a classification approval holds its records in one statement per rule.

Superseding a mapping withdraws the input approvals pinned to it, so every
classification rule approved from that mapping holds and re-queues the records
it classifies. The trigger did that one record at a time, running a separate
hold INSERT and enqueue INSERT per record under the project's access lock, and
ran the whole pass twice because OLD and NEW carried the same keys. On a
project with six approved rules of about ten thousand records each, one
supersede held the lock for over twenty minutes, so access refreshes,
materializations and "View as" checks all waited on it.

Each rule's records are now held with one statement, every record's refresh is
queued once across all the rules with one more, and an update that keeps the
keys the trigger reads runs one pass. The rules selected, the records held and
the work queued are unchanged.
"""

from pathlib import Path

from alembic import op

revision = "0880_classification_hold_batch"
down_revision = "0879_video_storyboards"
branch_labels = None
depends_on = None

_SQL = Path(__file__).parents[1] / "sql"


def _function(file: str, header: str) -> str:
    """The function a SQL file defines under `header`, as a replacement."""
    source = (_SQL / file).read_text()
    begin = source.index(header)
    end = source.index("$fn$;", begin) + len("$fn$;")
    return source[begin:end].replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION", 1)


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute((_SQL / "0880_classification_hold_batch.sql").read_text())


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(
        _function(
            "0699_access_input_revocation.sql",
            "CREATE FUNCTION lodge_private.invalidate_classification_approvals(",
        )
    )
