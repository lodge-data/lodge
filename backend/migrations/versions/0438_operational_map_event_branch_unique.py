"""Scope operational map event deduplication by project branch.

Revision ID: 0438
Revises: 0437
"""

from __future__ import annotations

from alembic import op

revision = "0438"
down_revision = "0437"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint(
        "operational_map_events_domain_event_id_key",
        "operational_map_events",
        type_="unique",
    )
    op.create_index(
        "uq_operational_map_events_domain_event_branch",
        "operational_map_events",
        ["domain_event_id", "project_branch_id"],
        unique=True,
        postgresql_nulls_not_distinct=True,
    )


def downgrade() -> None:
    op.drop_index(
        "uq_operational_map_events_domain_event_branch",
        table_name="operational_map_events",
    )
    op.create_unique_constraint(
        "operational_map_events_domain_event_id_key",
        "operational_map_events",
        ["domain_event_id"],
    )
