"""Re-analyze relationship evidence before a new tenant outgrows its statistics.

At the default 10% scale factor these multi-million-row tables let a new
tenant's first loads go unanalyzed, so the planner costed it as one row. Every
materialization inserts and cleanup deletes here, so they take the thresholds
0553 gave the other per-run materialization tables. Catalog-only (SHARE UPDATE
EXCLUSIVE): blocks no reads or writes.
"""

from alembic import op

from backend.migrations.lock_retry import execute_with_lock_retries

revision = "0864_rel_evidence_autovacuum"
down_revision = "0863_digest_freshness_covers"
branch_labels = None
depends_on = None

_SETTINGS = {
    "autovacuum_vacuum_scale_factor": "0.02",
    "autovacuum_vacuum_threshold": "1000",
    "autovacuum_vacuum_insert_scale_factor": "0.05",
    "autovacuum_vacuum_insert_threshold": "1000",
    "autovacuum_analyze_scale_factor": "0.01",
    "autovacuum_analyze_threshold": "1000",
}
_TABLES = ("ontology_relationship_contributions", "tabular_relationship_assertions")


def upgrade() -> None:
    values = ", ".join(f"{key} = {value}" for key, value in _SETTINGS.items())
    execute_with_lock_retries(op, [f"ALTER TABLE {table} SET ({values})" for table in _TABLES])


def downgrade() -> None:
    names = ", ".join(_SETTINGS)
    execute_with_lock_retries(op, [f"ALTER TABLE {table} RESET ({names})" for table in _TABLES])
