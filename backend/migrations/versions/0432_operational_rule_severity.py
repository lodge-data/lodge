"""Declared severity: operational_rules.severity.

A rule already records what it watches and what it does. It did not record how
much a firing MATTERS, so every firing arrived on the map at the same weight
and an operator scanning a hundred of them had no way to sort. This is that
declaration: three words, checked by the database, never a number.

The ``server_default`` sits on the column rather than only in the ORM.
``core/io/postgres_copy.copy_insert_values`` writes only the columns it was
handed, so a NOT NULL column defaulted in Python alone fails that COPY with a
NotNullViolation. Same reason 0405 set it for ``geo_binding`` and 0428 for
``geo_track_binding``.

Backfilling is a no-op by construction: the default fills every existing row as
part of the ADD COLUMN, and ``warning`` is the right value for rules written
before anyone could say otherwise -- they were all written to be noticed.

Revision ID: 0432
Revises: 0431
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0432"
down_revision = "0431"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "operational_rules",
        sa.Column(
            "severity",
            sa.String(length=16),
            server_default="warning",
            nullable=False,
        ),
    )
    op.create_check_constraint(
        "ck_operational_rule_severity",
        "operational_rules",
        "severity IN ('info','warning','critical')",
    )


def downgrade() -> None:
    op.drop_constraint("ck_operational_rule_severity", "operational_rules", type_="check")
    op.drop_column("operational_rules", "severity")
