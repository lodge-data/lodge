"""Persist only review samples for aggregate-first resolution candidates.

Revision ID: 0241
Revises: 0240
Create Date: 2026-06-01 14:20:00.000000
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "0241"
down_revision: Union[str, None] = "0240"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        UPDATE entity_resolution_contracts
        SET candidate_storage_policy =
            jsonb_set(
                jsonb_set(
                    COALESCE(candidate_storage_policy, '{}'::jsonb),
                    '{persist_actions}',
                    '["review"]'::jsonb,
                    true
                ),
                '{retain_actions}',
                '["review"]'::jsonb,
                true
            )
        WHERE COALESCE(candidate_storage_policy ->> 'mode', 'aggregate_first') = 'aggregate_first'
          AND COALESCE(
                (candidate_storage_policy ->> 'retain_decision_candidates')::boolean,
                false
              ) = false
        """
    )


def downgrade() -> None:
    op.execute(
        """
        UPDATE entity_resolution_contracts
        SET candidate_storage_policy =
            jsonb_set(
                COALESCE(candidate_storage_policy, '{}'::jsonb),
                '{persist_actions}',
                '["auto_merge", "cannot_link"]'::jsonb,
                true
            )
        WHERE COALESCE(candidate_storage_policy ->> 'mode', 'aggregate_first') = 'aggregate_first'
          AND COALESCE(
                (candidate_storage_policy ->> 'retain_decision_candidates')::boolean,
                false
              ) = false
        """
    )
