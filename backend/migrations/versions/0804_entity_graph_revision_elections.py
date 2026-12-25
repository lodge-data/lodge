"""Record each revision's survivor election per cluster (guarantee G6).

A cluster's survivor is the id every other record holds, so it must not move
when a mutable count does. Each revision now records the survivors it elected
or carried, with the reason (inherited from the parent, a person's decision, or
ranked). Replay, repair and checkpoints read the record instead of ranking the
cluster again.

Revisions written before this migration have no rows. Their survivors are the
canonical ends of their effective memberships, which is what readers use, so
nothing is backfilled: the first revision that touches such a cluster records
it as inherited.

Tenant row security is installed like every other tenant table. The table has
no project column, like ``entity_graph_effective_memberships``: a row follows
its revision, which belongs to one project and branch scope.

Revision ID: 0804
Revises: 0803
"""

import sqlalchemy as sa
from alembic import op

from backend.core.db.tenant_policies import install_statements, tenant_tables

revision = "0804"
down_revision = "0803"
branch_labels = None
depends_on = None

_TABLE = "entity_graph_revision_elections"


def upgrade() -> None:
    op.create_table(
        _TABLE,
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column(
            "revision_id",
            sa.Uuid(),
            sa.ForeignKey("entity_graph_revisions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        # A soft reference, like entity_graph_effective_memberships.
        sa.Column("survivor_entity_id", sa.Uuid(), nullable=False),
        sa.Column("reason", sa.String(length=32), nullable=False),
        sa.Column(
            "source_decision_id",
            sa.Uuid(),
            sa.ForeignKey("entity_resolution_decisions.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "elected_in_revision_id",
            sa.Uuid(),
            sa.ForeignKey("entity_graph_revisions.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.UniqueConstraint(
            "revision_id",
            "survivor_entity_id",
            name="uq_entity_graph_revision_election_survivor",
        ),
        sa.CheckConstraint(
            "reason IN ('inherited', 'human_decision', 'ranked')",
            name="ck_entity_graph_revision_election_reason",
        ),
    )
    op.create_index(f"ix_{_TABLE}_tenant_id", _TABLE, ["tenant_id"])
    op.create_index(f"ix_{_TABLE}_survivor", _TABLE, ["survivor_entity_id"])
    op.create_index(f"ix_{_TABLE}_decision", _TABLE, ["source_decision_id"])
    op.create_index(f"ix_{_TABLE}_elected_in", _TABLE, ["elected_in_revision_id"])

    for table in tenant_tables(op.get_bind()):
        if table.name == _TABLE:
            for statement in install_statements(table):
                op.execute(statement)


def downgrade() -> None:
    op.drop_table(_TABLE)
