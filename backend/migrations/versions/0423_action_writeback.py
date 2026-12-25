"""Action-owned entity property writeback.

Governed operations wrote straight into ``Entity.properties``, which tabular
materialization owns: its cleanup pass deletes every key a mapping does not
declare, so an operation-written field was silently purged on the next
materialization run. Three writers with different owners were sharing one
JSONB blob.

Read precedence is human override > action writeback > source.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0423"
down_revision = "0422"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "entity_profiles",
        sa.Column(
            "action_writeback",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
    )


def downgrade() -> None:
    op.drop_column("entity_profiles", "action_writeback")
