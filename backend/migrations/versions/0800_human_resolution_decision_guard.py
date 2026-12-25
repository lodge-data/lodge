"""A person's resolution decision governs its pair in every keyspace.

Decisions are unique per ``(tenant, project, branch, entity_type_name,
pair_key)``, and runs under a wildcard contract write ``'*'`` rows while manual
paths historically wrote the concrete type. The run upsert refused to overwrite
a person's cannot-link only within its own keyspace, so a ``'*'`` run could
write a twin beside a concrete-type human decision. Only the candidate filter
stood in the way.

A trigger now refuses any written row (an insert, checked per statement, or
an update that changes the pair, scope, status, protection or disposition,
checked per row) whose pair another row of the same scope holds as a human
decision: accepted or rejected, protected, and not ``auto_applied``. Rows
written before this revision are not re-checked until one of those columns
changes, so legacy twins stay readable and writable for unrelated columns. A
unique index could not be built here: databases already hold cross-keyspace
twins (``decision_for_pair`` ranks them), and resolving them is a decision
about which human outcome holds, not a schema step.

Human rejections are protected by definition from now on. Rejections recorded
by a person with ``protected = false`` (disposition ``manual``, ``confirmed``
or ``corrected``, which only the review paths write) become protected, so the
next run can no longer overwrite them. Rejections with no disposition predate
the column and cannot be attributed, so they are left as they are. So are the
multi-outcome import's insufficient-context closures, which carry that
disposition but were never a cannot-link: the evidence was too sparse to call
the pair different. Their note always contains the planner's marker.

Revision ID: 0800
Revises: 0799
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

from backend.migrations.lock_retry import execute_with_lock_retries
from backend.models.knowledge.entity_resolution_decisions import (
    HUMAN_PAIR_GUARD,
    HUMAN_PAIR_GUARD_FUNCTION_SQL,
    HUMAN_PAIR_GUARD_TRIGGER_SQL,
    human_decision_sql,
)

revision = "0800"
down_revision = "0799"
branch_labels = None
depends_on = None

_TABLE = "entity_resolution_decisions"
_INDEX = "ix_entity_resolution_decision_human_pair"
#: Written by the multi-outcome planner on every insufficient-context closure.
INSUFFICIENT_CONTEXT_NOTE_MARKER = (
    "finalized without protected cannot-link because evidence is insufficient"
)
PROTECT_HUMAN_REJECTIONS_SQL = (
    "UPDATE entity_resolution_decisions SET protected = TRUE, updated_at = now() "
    "WHERE status = 'rejected' AND protected IS FALSE "
    "AND resolution_disposition IN ('manual', 'confirmed', 'corrected') "
    f"AND COALESCE(decision_note, '') NOT LIKE '%{INSUFFICIENT_CONTEXT_NOTE_MARKER}%'"
)


def upgrade() -> None:
    op.execute(PROTECT_HUMAN_REJECTIONS_SQL)
    op.execute(HUMAN_PAIR_GUARD_FUNCTION_SQL)
    with op.get_context().autocommit_block():
        op.create_index(
            _INDEX,
            _TABLE,
            ["project_id", "pair_key"],
            postgresql_where=sa.text(human_decision_sql()),
            postgresql_concurrently=True,
            if_not_exists=True,
        )
    # One step, so writers never see the table with only one of the triggers.
    execute_with_lock_retries(op, ["; ".join(HUMAN_PAIR_GUARD_TRIGGER_SQL)])


def downgrade() -> None:
    execute_with_lock_retries(
        op,
        [
            f"DROP TRIGGER IF EXISTS {HUMAN_PAIR_GUARD}_insert ON {_TABLE}; "
            f"DROP TRIGGER IF EXISTS {HUMAN_PAIR_GUARD}_update ON {_TABLE}"
        ],
    )
    op.execute(f"DROP FUNCTION IF EXISTS {HUMAN_PAIR_GUARD}()")
    with op.get_context().autocommit_block():
        op.drop_index(_INDEX, table_name=_TABLE, postgresql_concurrently=True, if_exists=True)
