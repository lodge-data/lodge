"""Index the action-writeback JSONB so key lookups are not a full scan.

Reply correlation asks "which objects in this project carry a
provider_thread_id" once per project every five minutes. Without an index that
is a sequential scan of entity_profiles, which is one row per canonical entity
and therefore among the largest tables in a mature project.

Two details that are easy to get wrong here:

The index is on the ``-> 'properties'`` sub-object, not on the whole column,
because that is what the query tests. A GIN index on ``action_writeback``
cannot serve ``action_writeback -> 'properties' ? 'key'``.

The operator class is the default ``jsonb_ops``, not ``jsonb_path_ops``.
``jsonb_path_ops`` is smaller and faster but supports only containment
operators; the key-existence operator ``?`` this query uses is not among them,
so that class would build an index the planner could never use.

Revision ID: 0426
Revises: 0425
"""

from alembic import op

revision = "0426"
down_revision = "0425"
branch_labels = None
depends_on = None

INDEX_NAME = "ix_entity_profiles_action_writeback_properties"


def upgrade() -> None:
    op.execute(
        f"CREATE INDEX {INDEX_NAME} ON entity_profiles "
        "USING gin ((action_writeback -> 'properties'))"
    )


def downgrade() -> None:
    op.execute(f"DROP INDEX IF EXISTS {INDEX_NAME}")
