"""Index the colour-demand read the geographic prewarm runs at closeout.

``_recently_requested_color_properties`` asks ``network_graph_artifact_requests``
which colour properties this project's geographic pane has actually read,
newest first, and takes a handful. The table carried only single-column
indexes (``project_id``, ``projection_id``, ``dedupe_key``, ``scope_key``,
``status``, ``token_id``, ``heartbeat_at``, ``cancel_requested_at``) and
nothing on ``created_at``, so the planner could narrow to the project but then
had to fetch and sort every request row that project had ever written in order
to answer a LIMITed question. The ledger grows with every pane read and is
never trimmed, so that cost rises for the lifetime of the project.

This runs during materialization closeout, which is the path an operator is
waiting on, so the wrong shape here is felt as "the map is still building".

Partial on ``color_property IS NOT NULL``: the overwhelming majority of
requests are uncoloured, and the prewarm only ever asks about coloured ones,
so the partial index stays proportional to coloured demand rather than to the
whole ledger.

Created CONCURRENTLY because the table takes writes on every artifact request
on a live deployment, and a plain CREATE INDEX takes a lock that blocks them.

Operator note: a CONCURRENTLY build that fails partway leaves an INVALID index
behind. The planner ignores an invalid index, and the ``IF NOT EXISTS`` here
sees the name as taken and skips it, so a retry would report success while the
read quietly stayed unindexed. If this revision errors, drop the invalid index
before re-running:

    select indexrelid::regclass from pg_index
    where not indisvalid
      and indrelid = 'network_graph_artifact_requests'::regclass;
    DROP INDEX CONCURRENTLY ix_ngar_project_variant_created;
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0568"
down_revision: Union[str, None] = "0567"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

INDEX_NAME = "ix_ngar_project_variant_created"


def upgrade() -> None:
    # CONCURRENTLY cannot run inside a transaction block. autocommit_block is
    # the house mechanism for that (0035, 0039, 0166, 0171, 0447).
    with op.get_context().autocommit_block():
        op.execute(
            f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {INDEX_NAME} "
            "ON network_graph_artifact_requests "
            "(project_id, variant, created_at DESC) "
            "WHERE color_property IS NOT NULL"
        )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {INDEX_NAME}")
