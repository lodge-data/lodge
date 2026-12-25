"""Add multi-sender outbox pool, warmup ramp, and in-thread reply columns."""

from alembic import op

from backend.core.db.tenant_policies import TenantTable, install_statements

revision = "0969_outbox_multi_sender"
down_revision = "0968_tenant_memberships"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE outbox_senders (
            project_id uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
            connector_id uuid NOT NULL REFERENCES connector_configs(id) ON DELETE CASCADE,
            tenant_id uuid REFERENCES tenants(id) ON DELETE CASCADE,
            enabled boolean NOT NULL DEFAULT true,
            daily_limit integer NOT NULL CHECK (daily_limit BETWEEN 1 AND 500),
            warmup_started_at timestamptz,
            added_by uuid REFERENCES users(id) ON DELETE SET NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (project_id, connector_id)
        );
        CREATE INDEX ix_outbox_senders_tenant_id
            ON outbox_senders (tenant_id);
        CREATE INDEX ix_outbox_senders_connector_id
            ON outbox_senders (connector_id);
        CREATE INDEX ix_outbox_senders_added_by
            ON outbox_senders (added_by) WHERE added_by IS NOT NULL;

        INSERT INTO outbox_senders (
            project_id, connector_id, tenant_id, enabled, daily_limit, added_by
        )
        SELECT project_id, connector_id, tenant_id, true, daily_limit, enabled_by
        FROM outbox_schedules
        WHERE connector_id IS NOT NULL
        ON CONFLICT (project_id, connector_id) DO NOTHING;

        ALTER TABLE outbox_messages
            ADD COLUMN connector_id uuid REFERENCES connector_configs(id) ON DELETE SET NULL,
            ADD COLUMN provider_thread_id text,
            ADD COLUMN rfc_message_id text,
            ADD COLUMN in_reply_to text;

        CREATE INDEX ix_outbox_messages_connector_id
            ON outbox_messages (connector_id) WHERE connector_id IS NOT NULL;
        CREATE INDEX ix_outbox_messages_project_sender_attempts
            ON outbox_messages (project_id, connector_id, attempted_at)
            WHERE attempted_at IS NOT NULL;
        CREATE INDEX ix_outbox_messages_project_recipient_sent
            ON outbox_messages (project_id, recipient, completed_at DESC)
            WHERE status = 'sent';
        CREATE INDEX ix_outbox_messages_project_thread
            ON outbox_messages (project_id, provider_thread_id)
            WHERE provider_thread_id IS NOT NULL;
    """)
    for statement in install_statements(TenantTable("outbox_senders", True)):
        op.execute(statement)


def downgrade() -> None:
    op.execute("""
        DROP INDEX IF EXISTS ix_outbox_messages_project_thread;
        DROP INDEX IF EXISTS ix_outbox_messages_project_recipient_sent;
        DROP INDEX IF EXISTS ix_outbox_messages_project_sender_attempts;
        DROP INDEX IF EXISTS ix_outbox_messages_connector_id;
        ALTER TABLE outbox_messages
            DROP COLUMN IF EXISTS in_reply_to,
            DROP COLUMN IF EXISTS rfc_message_id,
            DROP COLUMN IF EXISTS provider_thread_id,
            DROP COLUMN IF EXISTS connector_id;
    """)
    op.drop_table("outbox_senders")
