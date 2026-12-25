"""Vacuum materialization sidecars before bulk rebuild churn accumulates.

Revision ID: 0553
Revises: 0552
"""

from alembic import op

revision = "0553"
down_revision = "0552"
branch_labels = None
depends_on = None

# These sidecars previously inherited the server's 20% vacuum / 10% analyze
# thresholds. A rebuild can replace hundreds of thousands of rows before those
# thresholds fire. Keep PostgreSQL's normal background worker and I/O budget.
_TABLES = (
    "entity_identifier_claims",
    "entity_search_terms",
    "entity_timeseries_source_refs",
    "entity_timeseries_property_refs",
    "entity_timeseries_cache",
    "entity_timeseries_observations",
)
_OPTIONS = {
    "autovacuum_vacuum_scale_factor": "0.02",
    "autovacuum_vacuum_threshold": "1000",
    "autovacuum_vacuum_insert_scale_factor": "0.05",
    "autovacuum_vacuum_insert_threshold": "1000",
    "autovacuum_analyze_scale_factor": "0.01",
    "autovacuum_analyze_threshold": "1000",
}


def upgrade() -> None:
    options = ", ".join(f"{key} = {value}" for key, value in _OPTIONS.items())
    for table in _TABLES:
        op.execute(f"ALTER TABLE {table} SET ({options})")


def downgrade() -> None:
    options = ", ".join(_OPTIONS)
    for table in _TABLES:
        op.execute(f"ALTER TABLE {table} RESET ({options})")
