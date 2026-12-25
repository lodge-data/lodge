"""Hosts sandboxed agent code may reach without an operator prompt.

Empty or absent is the safe default and the one every existing project
gets: an attended run asks the operator per host, and an unattended run
is refused. The column exists so scheduled work can reach a reviewed set
of hosts without a prompt nobody would be there to answer.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0387"
down_revision = "0386"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "projects",
        sa.Column("egress_allowed_hosts", JSONB(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("projects", "egress_allowed_hosts")
