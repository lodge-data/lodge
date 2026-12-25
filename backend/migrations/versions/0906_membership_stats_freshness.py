"""Keep effective-membership statistics fresh as revisions are written.

Endpoint identity reads probe a revision's persisted effective set once per
endpoint: ``revision_id = :revision AND member_entity_id = :entity``. When
one revision holds almost every row and the table has not been analyzed since
smaller revisions were written, its statistics list only a few revisions, so the
planner costs every other revision at one row. The revision-only index then tied with the unique
``(revision_id, member_entity_id)`` index and won. Each probe of an
active revision then reads all of its members, and a page of records probes
every endpoint that way in each of several statements.

At the default 10% scale factor, the table re-analyzes only after a tenth of its
rows change, so a revision of a few hundred members is never seen. Analyzing
after 200 changed rows (inserts plus the prior revision's pruned rows) brings
each newly written revision into the statistics. The
upgrade also analyzes now. Both are catalog-only (SHARE UPDATE EXCLUSIVE) and
block no reads or writes.
"""

from alembic import op

from backend.migrations.lock_retry import execute_with_lock_retries

revision = "0906_membership_stats_freshness"
down_revision = "0905_viewer_session_app_unlocked"
branch_labels = None
depends_on = None

_TABLE = "entity_graph_effective_memberships"
_SETTINGS = {
    "autovacuum_analyze_scale_factor": "0",
    "autovacuum_analyze_threshold": "200",
}


def upgrade() -> None:
    values = ", ".join(f"{key} = {value}" for key, value in _SETTINGS.items())
    execute_with_lock_retries(op, [f"ALTER TABLE {_TABLE} SET ({values})", f"ANALYZE {_TABLE}"])


def downgrade() -> None:
    names = ", ".join(_SETTINGS)
    execute_with_lock_retries(op, [f"ALTER TABLE {_TABLE} RESET ({names})"])
