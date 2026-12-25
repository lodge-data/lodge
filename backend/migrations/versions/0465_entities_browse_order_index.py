"""Index the entity browser's default ordering.

``active_entity_ids_for_project`` — the query behind every entity-browser
page, picker, and the /api/ontology/entities default view — selects a
project's unarchived rows ordered by ``mention_count DESC, id ASC`` with a
LIMIT. ``entities`` carries twenty indexes, and not one covers that sort:
on a large project the planner bitmap-scans every project row and top-N
sorts, which takes many seconds cold. The buffer cache cannot keep the heap
warm across projects, so users pay that on ordinary browsing.

The composite is deliberately (project_id, mention_count DESC, id) WITHOUT
tenant_id: the read model's tenant predicate is an OR over NULL/equality,
which the planner cannot pin as an index equality — including tenant_id
would break the sorted-scan property and reintroduce the top-N sort. A
project belongs to exactly one tenant, so the per-row tenant filter after
the index scan discards nothing in practice. The planner walks the index in
order and stops at LIMIT: ~50 heap fetches instead of ~68,000 reads.

Created CONCURRENTLY: entities is hot on a live deployment and a plain
CREATE INDEX blocks the writes extraction and resolution perform
continuously (and a blocked DDL statement queues every later reader behind
it — see the migration lock-queue incident).

Operator note: a CONCURRENTLY build that fails partway leaves an INVALID
index behind. The planner ignores an invalid index, and the IF NOT EXISTS
here sees the name as taken and skips it, so a retry would report success
while the scan quietly stayed unindexed. If this revision errors, drop the
invalid index before re-running:

    select indexrelid::regclass from pg_index
    where not indisvalid and indrelid = 'entities'::regclass;
    DROP INDEX CONCURRENTLY <name>;
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0465"
down_revision: Union[str, None] = "0464"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # CONCURRENTLY cannot run inside a transaction block; autocommit_block is
    # the house mechanism (0035, 0171, 0447).
    with op.get_context().autocommit_block():
        op.execute(
            "CREATE INDEX CONCURRENTLY IF NOT EXISTS "
            "ix_entities_project_active_mentions "
            "ON entities (project_id, mention_count DESC, id) "
            "WHERE archived_at IS NULL"
        )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS ix_entities_project_active_mentions")
