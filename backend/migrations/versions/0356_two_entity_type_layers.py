"""Collapse entity type strata to world and operational.

Revision ID: 0356
Revises: 0355
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0356"
down_revision = "0355"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint(
        "ck_entity_type_def_stratum",
        "entity_type_definitions",
        type_="check",
    )
    op.execute(
        sa.text(
            """
            UPDATE entity_type_definitions
            SET stratum = 'operational', parent_type = NULL
            WHERE stratum IN ('actor', 'evidence')
            """
        )
    )
    op.create_check_constraint(
        "ck_entity_type_def_stratum",
        "entity_type_definitions",
        "stratum IN ('world','operational')",
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_entity_type_def_stratum",
        "entity_type_definitions",
        type_="check",
    )
    op.create_check_constraint(
        "ck_entity_type_def_stratum",
        "entity_type_definitions",
        "stratum IN ('world','operational','actor','evidence')",
    )
