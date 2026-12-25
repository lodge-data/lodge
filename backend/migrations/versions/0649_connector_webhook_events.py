"""Durable signed connector event inbox.

Revision ID: 0649
Revises: 0648
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from backend.core.db.tenant_policies import install_statements, tenant_tables

revision = "0649"
down_revision = "0648"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "connector_webhook_events",
        sa.Column("connector_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("event_id", sa.String(64), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("raw_body", sa.Text(), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("job_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.PrimaryKeyConstraint("connector_id", "event_id"),
        sa.ForeignKeyConstraint(["connector_id"], ["connector_configs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["job_id"],
            ["ingestion_jobs.id"],
            ondelete="SET NULL",
            deferrable=True,
            initially="DEFERRED",
        ),
    )
    op.create_index(
        "ix_connector_webhook_events_tenant_id", "connector_webhook_events", ["tenant_id"]
    )
    op.create_index(
        "ix_connector_webhook_events_project_id", "connector_webhook_events", ["project_id"]
    )
    op.create_index(
        "ix_connector_webhook_events_pending", "connector_webhook_events", ["job_id", "received_at"]
    )
    for table in tenant_tables(op.get_bind()):
        if table.name == "connector_webhook_events":
            for statement in install_statements(table):
                op.execute(statement)


def downgrade():
    op.drop_table("connector_webhook_events")
