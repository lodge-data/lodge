"""Backfill default activation gates for resolution contracts.

Revision ID: 0280
Revises: 0279
Create Date: 2026-06-07

Default non-disabled entity-resolution contracts need the same run-level safety
gates as source-defined contracts. Without this backfill, old default contracts
can still run auto-resolution work with an empty activation gate config.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0280"
down_revision = "0279"
branch_labels = None
depends_on = None

_DEFAULT_GATE_SQL = """
jsonb_build_object(
    'enabled', true,
    'fail_on_candidate_truncation', true,
    'max_hard_identifier_conflicts', 0,
    'max_divergent_composite_key_blocks', 0,
    'max_divergent_duplicate_block_size', 25,
    'max_duplicate_block_size', 200,
    'max_candidate_pairs_considered', 100000
)
"""


def upgrade() -> None:
    op.execute(
        sa.text(
            f"""
            UPDATE entity_resolution_contracts
            SET activation_gate_config = {_DEFAULT_GATE_SQL}
            WHERE strategy <> 'disabled'
              AND activation_gate_config = '{{}}'::jsonb
            """
        )
    )


def downgrade() -> None:
    op.execute(
        sa.text(
            f"""
            UPDATE entity_resolution_contracts
            SET activation_gate_config = '{{}}'::jsonb
            WHERE strategy <> 'disabled'
              AND activation_gate_config = {_DEFAULT_GATE_SQL}
            """
        )
    )
