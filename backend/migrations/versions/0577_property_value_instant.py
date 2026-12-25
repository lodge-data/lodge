"""keep the time of day of a date property value

A ``date`` property usually carries an instant: ``published_at``,
``occurred_at``, ``first_seen``. ``value_date`` is a DATE, so the sidecar
kept only the day and ordering by such a property shuffled everything that
shared a day -- the newest headline of today was whichever row Postgres
reached first. ``value_timestamp`` keeps the instant beside the day, so the
existing day-granular filters are untouched and ordering can be exact.

Revision ID: 0577
Revises: 0576
Create Date: 2026-09-19 23:30:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0577"
down_revision = "0576"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "ontology_property_values",
        sa.Column("value_timestamp", sa.DateTime(timezone=True), nullable=True),
    )
    # The ordering lateral looks up one property of one entity and takes the
    # extreme value, so the index leads with the scope and the property name
    # and carries the instant for the ORDER BY.
    op.create_index(
        "ix_ontology_property_values_instant",
        "ontology_property_values",
        ["project_id", "tenant_id", "property_name", "value_timestamp"],
        unique=False,
        postgresql_where=sa.text("value_timestamp IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index(
        "ix_ontology_property_values_instant", table_name="ontology_property_values"
    )
    op.drop_column("ontology_property_values", "value_timestamp")
