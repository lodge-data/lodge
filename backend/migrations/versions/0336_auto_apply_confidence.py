"""Add the M3 auto-apply confidence gate to entity resolution contracts.

The categorical model applies the adjudicator's outcome directly. This single
per-contract confidence gate lets a served M3 reranker auto-apply only its
confident decisive outcomes; below-threshold (and insufficient_context) verdicts
escalate to the LLM judge. Default 0.0 preserves auto-apply-everything. This is
NOT the deleted 2-way match-probability threshold (see 0335).

Revision ID: 0336
Revises: 0335
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0336"
down_revision = "0335"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "entity_resolution_contracts",
        sa.Column(
            "auto_apply_confidence",
            sa.Float(),
            server_default="0.0",
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("entity_resolution_contracts", "auto_apply_confidence")
