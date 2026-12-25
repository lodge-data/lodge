"""disable regulatory submission resolution until composite keys exist

Revision ID: 0227
Revises: 0226
Create Date: 2026-05-29 22:05:00.000000
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "0227"
down_revision: Union[str, None] = "0226"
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
                    'regulatory_submission_requires_composite_source_key_resolution'
                )
        WHERE entity_type_name = 'regulatory_submission'
        """
    )


def downgrade() -> None:
    op.execute(
        """
        UPDATE entity_resolution_contracts
        SET strategy = 'probabilistic_auto',
            hard_identifier_namespaces = '["fda_application_number"]'::jsonb
        WHERE entity_type_name = 'regulatory_submission'
        """
    )
