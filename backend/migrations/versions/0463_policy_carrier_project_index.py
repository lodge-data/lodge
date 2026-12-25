"""Make the policy-carrier probe instant: an index it can answer from,
and the statistics that let the planner choose it.

Entity search asks "does this project carry ANY policy block" before
paying the carrier-matching scan. Without an index that is a
seq scan over every entity's JSONB, on every search. Two causes,
each needing its own index:

1. The 0409 index is ``(id) WHERE carrier``: nothing in it answers a
   per-project probe. ``ix_entities_policy_carrier_project`` keys the
   same partial predicate on ``project_id``.
2. The planner's default selectivity for ``properties -> key IS NOT
   NULL`` claims ~a quarter of the table matches, which makes an
   early-abort seq scan look one page deep — so it ignored partial
   indexes entirely (measured: still seq-scanned with the new index
   present). ``ix_entities_policy_key_stats`` indexes the boolean
   existence expression. That is deliberately boolean because the
   ``properties`` column is PostgreSQL ``json``, which has no btree
   operator class. ANALYZE can still collect the true false/true
   distribution; with honest stats the probe plans as an index-only
   scan (measured: 0.006 ms on the same shape).

Both indexes are empty on any corpus without policies. Built
CONCURRENTLY: the stats index scans the whole entities table to build,
and a SHARE lock on a live box queues writes behind it.
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "0463"
down_revision: Union[str, None] = "0462"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# Must stay CHARACTER FOR CHARACTER what the read paths spell (see 0409's
# note on partial-index predicate proving).
_PREDICATE = "(properties -> '__lodge_policy__') IS NOT NULL"


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute(
            "CREATE INDEX CONCURRENTLY IF NOT EXISTS "
            "ix_entities_policy_carrier_project "
            f"ON entities (project_id) WHERE {_PREDICATE}"
        )
        op.execute(
            "CREATE INDEX CONCURRENTLY IF NOT EXISTS "
            "ix_entities_policy_key_stats "
            "ON entities (((properties -> '__lodge_policy__') IS NOT NULL))"
        )
        # The stats index only helps once ANALYZE has read through it.
        op.execute("ANALYZE entities")


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS ix_entities_policy_key_stats")
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS ix_entities_policy_carrier_project")
