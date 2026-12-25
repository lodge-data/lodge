"""add resolution contract strategies and revision-first run controls

Revision ID: 0225
Revises: 0224
Create Date: 2026-05-29 13:30:00.000000
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0225"
down_revision: Union[str, None] = "0224"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "entity_resolution_contracts",
        sa.Column(
            "strategy",
            sa.String(length=32),
            nullable=False,
            server_default="probabilistic_auto",
        ),
    )
    op.add_column(
        "entity_resolution_contracts",
        sa.Column(
            "candidate_storage_policy",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
    )
    op.add_column(
        "entity_resolution_contracts",
        sa.Column("qa_sample_size", sa.Integer(), nullable=False, server_default="200"),
    )
    op.add_column(
        "entity_resolution_contracts",
        sa.Column(
            "activation_gate_config",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
    )
    op.add_column(
        "entity_resolution_contracts",
        sa.Column(
            "cluster_validation_policy",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
    )

    op.execute(
        """
        UPDATE entity_resolution_contracts
        SET strategy = CASE
            WHEN entity_type_name LIKE 'derived_%' THEN 'disabled'
            WHEN entity_type_name IN (
                'coauthorship_edge',
                'authorship',
                'clinical_trial_site',
                'clinical_trial_outcome',
                'drug_safety_signal'
            ) THEN 'deterministic_only'
            ELSE strategy
        END
        """
    )
    op.execute(
        """
        UPDATE entity_resolution_contracts
        SET candidate_storage_policy = jsonb_build_object(
            'mode', 'aggregate_first',
            'persist_actions', jsonb_build_array('auto_merge', 'cannot_link'),
            'persist_review_samples', true
        )
        WHERE candidate_storage_policy = '{}'::jsonb
        """
    )
    op.execute(
        """
        UPDATE entity_resolution_contracts
        SET cluster_validation_policy = jsonb_build_object(
            'person_probabilistic_auto_merge', false,
            'require_no_hard_identifier_conflicts', true
        )
        WHERE cluster_validation_policy = '{}'::jsonb
        """
    )


def downgrade() -> None:
    op.drop_column("entity_resolution_contracts", "cluster_validation_policy")
    op.drop_column("entity_resolution_contracts", "activation_gate_config")
    op.drop_column("entity_resolution_contracts", "qa_sample_size")
    op.drop_column("entity_resolution_contracts", "candidate_storage_policy")
    op.drop_column("entity_resolution_contracts", "strategy")
