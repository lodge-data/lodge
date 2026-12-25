"""Asset-graph execution timestamps become ``timestamptz``.

The sensor tick skips an event its asset already processed by comparing
``last_trigger_event_at`` (or ``last_finished_at``) with the event's aware
``emitted_at`` in Python. These columns were ``timestamp without time zone``:
an aware write was stored as the session's wall clock and read back naive, and
the reader took naive values as UTC. On a database whose TimeZone is not UTC
every processed event therefore looked newer than its execution, and the same
``datatable.materialized`` event re-dispatched its mapping every tick for the
whole lookback hour. ``next_attempt_at`` (retry backoff) and the started,
finished, dead-lettered, created and updated stamps had the same skew.

The table is a small queue (one row per asset partition) but the dispatch tick
and drain workers touch it constantly, so the ALTER runs through
``execute_with_lock_retries`` rather than failing the deploy on one lock miss.

The conversion reads each stored value in the session TimeZone, which is how
it was written, so every row keeps the instant it recorded: unchanged on a UTC
database, corrected on any other.

Revision ID: 0923_graph_exec_timestamptz
Revises: 0922_access_hold_age
"""

from alembic import op

from backend.migrations.lock_retry import execute_with_lock_retries

revision = "0923_graph_exec_timestamptz"
down_revision = "0922_access_hold_age"
branch_labels = None
depends_on = None

COLUMNS = (
    "created_at",
    "updated_at",
    "last_started_at",
    "last_finished_at",
    "last_trigger_event_at",
    "next_attempt_at",
    "dead_lettered_at",
)


def _retype(target: str) -> None:
    # One statement, so the table is rewritten once. Retyping a column to the
    # type it already has is a no-op, so a deploy that re-runs it is safe.
    retype = ", ".join(
        f"ALTER COLUMN {column} TYPE {target} USING {column}::{target}" for column in COLUMNS
    )
    execute_with_lock_retries(op, [f"ALTER TABLE asset_graph_executions {retype}"])


def upgrade() -> None:
    _retype("timestamptz")


def downgrade() -> None:
    _retype("timestamp")
