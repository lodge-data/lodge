"""Tune autovacuum for high-churn ontology projection tables.

Revision ID: 0250
Revises: 0249
Create Date: 2026-06-02
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "0250"
down_revision: Union[str, None] = "0249"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

PROJECTION_CHURN_TABLE_OPTIONS = {
    "network_graph_projection_edges": {
        "autovacuum_vacuum_scale_factor": "0.02",
        "autovacuum_analyze_scale_factor": "0.01",
        "autovacuum_vacuum_threshold": "1000",
        "autovacuum_analyze_threshold": "1000",
    },
    "network_graph_projection_nodes": {
        "autovacuum_vacuum_scale_factor": "0.02",
        "autovacuum_analyze_scale_factor": "0.01",
        "autovacuum_vacuum_threshold": "500",
        "autovacuum_analyze_threshold": "500",
    },
    "network_graph_projections": {
        "autovacuum_vacuum_scale_factor": "0.02",
        "autovacuum_analyze_scale_factor": "0.01",
        "autovacuum_vacuum_threshold": "50",
        "autovacuum_analyze_threshold": "50",
    },
}

CANONICAL_READ_MODEL_TABLE_OPTIONS = {
    "entities": {
        "autovacuum_vacuum_scale_factor": "0.05",
        "autovacuum_analyze_scale_factor": "0.02",
        "autovacuum_vacuum_threshold": "1000",
        "autovacuum_analyze_threshold": "1000",
    },
    "entity_relationships": {
        "autovacuum_vacuum_scale_factor": "0.05",
        "autovacuum_analyze_scale_factor": "0.02",
        "autovacuum_vacuum_threshold": "1000",
        "autovacuum_analyze_threshold": "1000",
    },
}


def upgrade() -> None:
    for table_name, options in {
        **PROJECTION_CHURN_TABLE_OPTIONS,
        **CANONICAL_READ_MODEL_TABLE_OPTIONS,
    }.items():
        _set_table_options(table_name, options)


def downgrade() -> None:
    for table_name, options in {
        **PROJECTION_CHURN_TABLE_OPTIONS,
        **CANONICAL_READ_MODEL_TABLE_OPTIONS,
    }.items():
        _reset_table_options(table_name, tuple(options))


def _set_table_options(table_name: str, options: dict[str, str]) -> None:
    option_sql = ", ".join(f"{name} = {value}" for name, value in sorted(options.items()))
    op.execute(f"ALTER TABLE {table_name} SET ({option_sql})")


def _reset_table_options(table_name: str, option_names: tuple[str, ...]) -> None:
    option_sql = ", ".join(sorted(option_names))
    op.execute(f"ALTER TABLE {table_name} RESET ({option_sql})")
