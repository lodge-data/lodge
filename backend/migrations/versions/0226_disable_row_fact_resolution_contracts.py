"""disable row/fact resolution contracts until composite keys exist

Revision ID: 0226
Revises: 0225
Create Date: 2026-05-29 18:30:00.000000
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "0226"
down_revision: Union[str, None] = "0225"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        UPDATE entity_resolution_contracts
        SET strategy = 'disabled',
            hard_identifier_namespaces = '[]'::jsonb,
            weak_identifier_namespaces = '[]'::jsonb,
            splink_blocking_config = '{}'::jsonb,
            splink_comparison_config = '{}'::jsonb,
            metadata_json = COALESCE(metadata_json, '{}'::jsonb)
                || jsonb_build_object(
                    'disabled_reason',
                    'row_fact_requires_composite_source_key_resolution'
                )
        WHERE entity_type_name LIKE 'derived_%'
           OR entity_type_name IN (
                'authorship',
                'coauthorship_edge',
                'clinical_trial_outcome',
                'clinical_trial_site',
                'drug_safety_signal'
           )
        """
    )


def downgrade() -> None:
    op.execute(
        """
        UPDATE entity_resolution_contracts
        SET strategy = 'deterministic_only'
        WHERE entity_type_name IN (
            'authorship',
            'coauthorship_edge',
            'clinical_trial_outcome',
            'clinical_trial_site',
            'drug_safety_signal'
        )
        """
    )
