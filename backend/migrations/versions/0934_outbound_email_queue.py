"""Persist paced email schedules and message attempts."""

from alembic import op

from backend.core.db.tenant_policies import install_statements, tenant_tables

revision = "0934_outbound_email_queue"
down_revision = "0933_spreadsheet_seed_tx"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE outbox_schedules (
            project_id uuid PRIMARY KEY REFERENCES projects(id) ON DELETE CASCADE,
            tenant_id uuid REFERENCES tenants(id) ON DELETE CASCADE,
            enabled boolean NOT NULL DEFAULT false,
            connector_id uuid REFERENCES connector_configs(id) ON DELETE SET NULL,
            enabled_by uuid REFERENCES users(id) ON DELETE SET NULL,
            timezone_name text NOT NULL,
            starts_at time NOT NULL,
            ends_at time NOT NULL,
            daily_limit integer NOT NULL CHECK (daily_limit BETWEEN 1 AND 500),
            weekdays integer NOT NULL CHECK (weekdays BETWEEN 1 AND 127),
            CHECK (starts_at < ends_at)
        );
        CREATE TABLE outbox_messages (
            id uuid NOT NULL,
            project_id uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
            tenant_id uuid REFERENCES tenants(id) ON DELETE CASCADE,
            queued_by uuid REFERENCES users(id) ON DELETE SET NULL,
            recipient text NOT NULL,
            subject text NOT NULL,
            body text NOT NULL,
            status text NOT NULL CHECK
                (status IN ('queued', 'sending', 'sent', 'cancelled', 'unconfirmed', 'blocked')),
            queued_at timestamptz NOT NULL,
            attempted_at timestamptz,
            completed_at timestamptz,
            provider_message_id text,
            error text,
            PRIMARY KEY (id, project_id)
        );
        CREATE INDEX ix_outbox_messages_project_queue
            ON outbox_messages (project_id, status, queued_at, id);
        CREATE INDEX ix_outbox_messages_project_history
            ON outbox_messages (project_id, queued_at DESC, id DESC);
        CREATE INDEX ix_outbox_messages_project_attempts
            ON outbox_messages (project_id, attempted_at) WHERE attempted_at IS NOT NULL;
    """)
    for table in tenant_tables(op.get_bind()):
        if table.name in {"outbox_schedules", "outbox_messages"}:
            for statement in install_statements(table):
                op.execute(statement)


def downgrade() -> None:
    op.drop_table("outbox_messages")
    op.drop_table("outbox_schedules")
