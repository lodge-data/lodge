"""Per-sender SMS opt-out state reported by Twilio.

Revision ID: 0672
Revises: 0671
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from backend.core.db.tenant_policies import install_statements, tenant_tables

revision = "0672"
down_revision = "0671"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "sms_opt_outs",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("sender", sa.String(64), nullable=False),
        sa.Column("phone_number", sa.String(32), nullable=False),
        sa.Column("opted_out", sa.Boolean(), nullable=False),
        sa.Column("reason", sa.String(64), nullable=False),
        sa.Column(
            "connector_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("connector_configs.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "tenant_id",
            "sender",
            "phone_number",
            name="uq_sms_opt_out_recipient",
            postgresql_nulls_not_distinct=True,
        ),
    )
    op.create_index("ix_sms_opt_outs_tenant_id", "sms_opt_outs", ["tenant_id"])
    op.create_index("ix_sms_opt_outs_connector_id", "sms_opt_outs", ["connector_id"])
    for table in tenant_tables(op.get_bind()):
        if table.name == "sms_opt_outs":
            for statement in install_statements(table):
                op.execute(statement)


def downgrade():
    op.drop_table("sms_opt_outs")
