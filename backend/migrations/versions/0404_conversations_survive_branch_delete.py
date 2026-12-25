"""Deleting a branch must not delete the conversations held in it.

The conversation plane -- conversations, their messages, durable agent goals,
and workspace tabs -- referenced ``project_branches`` with ON DELETE CASCADE.
Deleting a branch therefore deleted every conversation stamped with it, along
with the whole transcript.

``purge_branch_state`` already excludes these tables by name, deliberately:
CONVERSATION_PLANE_TABLES exists so a branch purge leaves the operator's
conversations alone. The database cascade defeated that exclusion entirely.
The application declined to delete them and Postgres deleted them anyway.

The cascade is an artifact rather than a decision. Migration 0398 produced
``project_branch_id`` by renaming ``simulation_environment_id`` /
``test_run_id``, inheriting the delete rule those columns carried. Cascading
was reasonable when the parent was a simulation run that owned its
conversations. A project branch is a workspace you check out, and a
conversation belongs to the person, not to whichever branch was active when
they opened it.

SET NULL keeps the conversation and returns it to Main, which is exactly what
the read overlay already expects: CONVERSATION_PLANE_TABLES is skipped by
branch scoping, so a Main-owned conversation stays visible from everywhere.

Revision ID: 0404
Revises: 0403
"""

from __future__ import annotations

from alembic import op

revision = "0404"
down_revision = "0403"
branch_labels = None
depends_on = None

_TABLES = (
    "conversations",
    "messages",
    "conversation_agent_goals",
    "conversation_workspace_tabs",
)

#: Constraint names are read from the catalog rather than assumed: these FKs
#: arrived through a column rename, so their names follow the old column.
_FIND_FK = """
select c.conname
from pg_constraint c
where c.contype = 'f'
  and c.conrelid = to_regclass(:table)
  and c.confrelid = to_regclass('project_branches')
"""


def _retarget(delete_rule: str) -> None:
    from sqlalchemy import text

    bind = op.get_bind()
    for table in _TABLES:
        if bind.execute(text("select to_regclass(:t)"), {"t": table}).scalar() is None:
            continue
        names = [row[0] for row in bind.execute(text(_FIND_FK), {"table": table}).all()]
        for name in names:
            op.execute(f'ALTER TABLE {table} DROP CONSTRAINT "{name}"')
        # One constraint per table after this, named predictably so the next
        # migration does not have to go looking again.
        op.execute(
            f"ALTER TABLE {table} "
            f"ADD CONSTRAINT {table}_project_branch_id_fkey "
            f"FOREIGN KEY (project_branch_id) REFERENCES project_branches(id) "
            f"ON DELETE {delete_rule}"
        )


def upgrade() -> None:
    _retarget("SET NULL")


def downgrade() -> None:
    _retarget("CASCADE")
