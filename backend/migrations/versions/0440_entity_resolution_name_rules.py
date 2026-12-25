"""Approved per-name resolution rules, and an index that can serve them.

Revision ID: 0440
Revises: 0439
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0440"
down_revision = "0439"
branch_labels = None
depends_on = None

# Must stay character-identical to
# ``name_rules.name_rule_sql.normalized_name_sql``: the planner matches an
# expression index only on the exact expression, so any drift silently turns
# the lane back into a sequential scan.
_NORMALIZED_NAME = "btrim(regexp_replace(lower(canonical_name), '[^a-z0-9]+', ' ', 'g'))"


def upgrade() -> None:
    op.add_column(
        "entity_resolution_contracts",
        sa.Column(
            "name_rules",
            JSONB(),
            nullable=False,
            # server_default as well as the model default: COPY-based writers
            # bypass Python defaults and would hit a NotNullViolation.
            server_default=sa.text("'[]'::jsonb"),
        ),
    )
    # Without this the lane recomputes the regexp for every active entity of
    # the type on every run, even when a single rule exists. The existing
    # ix_entities_active_type_normalized_name indexes a DIFFERENT expression
    # (whitespace collapse only), so the planner cannot use it here.
    op.create_index(
        "ix_entities_active_type_rule_name",
        "entities",
        ["project_id", "tenant_id", "entity_type", sa.text(f"({_NORMALIZED_NAME})")],
        postgresql_where=sa.text("archived_at IS NULL"),
    )


def downgrade() -> None:
    op.drop_index("ix_entities_active_type_rule_name", table_name="entities")
    op.drop_column("entity_resolution_contracts", "name_rules")
