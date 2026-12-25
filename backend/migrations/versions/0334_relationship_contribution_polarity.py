"""Add polarity to ontology relationship contributions.

A negated contribution is a denial (the document asserts the relationship does
NOT hold). Denials are never graph edges; the projected EntityRelationship is
derived from the net polarity of its contributions. Existing rows default to
``asserted`` (the prior implicit behavior).

Revision ID: 0334
Revises: 0333
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0334"
down_revision = "0333"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "ontology_relationship_contributions",
        sa.Column(
            "polarity",
            sa.String(length=32),
            server_default="asserted",
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("ontology_relationship_contributions", "polarity")
