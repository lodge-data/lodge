"""Microsoft Marketplace billing for self-serve tenants.

Tenants gain ``marketplace``: ``microsoft`` for an organization whose plan is
bought and billed through Microsoft Marketplace, NULL otherwise.
``marketplace_subscriptions`` mirrors each marketplace subscription and the
tenant it configured. ``marketplace_operations`` records every verified
webhook operation once, so a redelivery never applies twice.

Revision ID: 0928_marketplace_subscriptions
Revises: 0927_app_template_source
"""

from alembic import op

from backend.core.db.tenant_policies import install_statements, tenant_tables
from backend.migrations.lock_retry import execute_with_lock_retries

revision = "0928_marketplace_subscriptions"
down_revision = "0927_app_template_source"
branch_labels = None
depends_on = None

_TABLES = ("marketplace_subscriptions", "marketplace_operations")


def upgrade() -> None:
    execute_with_lock_retries(
        op,
        [
            "ALTER TABLE tenants ADD COLUMN marketplace varchar(16), "
            "ADD CONSTRAINT ck_tenant_marketplace "
            "CHECK (marketplace IS NULL OR marketplace IN ('microsoft'))",
        ],
    )
    op.execute("""
        CREATE TABLE marketplace_subscriptions (
            id uuid PRIMARY KEY,
            tenant_id uuid REFERENCES tenants(id) ON DELETE SET NULL,
            marketplace varchar(16) NOT NULL,
            external_id varchar(255) NOT NULL,
            offer_id varchar(255) NOT NULL,
            plan_id varchar(64) NOT NULL,
            status varchar(16) NOT NULL,
            is_test boolean NOT NULL DEFAULT false,
            purchaser_tenant_id varchar(64),
            purchaser_object_id varchar(64),
            purchaser_email varchar(320),
            beneficiary_tenant_id varchar(64),
            beneficiary_object_id varchar(64),
            beneficiary_email varchar(320),
            activated_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT uq_marketplace_subscription UNIQUE (marketplace, external_id),
            CONSTRAINT ck_marketplace_subscription_market CHECK (marketplace IN ('microsoft')),
            CONSTRAINT ck_marketplace_subscription_status
                CHECK (status IN ('pending', 'subscribed', 'suspended', 'unsubscribed'))
        );
        CREATE INDEX ix_marketplace_subscriptions_tenant_id
            ON marketplace_subscriptions (tenant_id);
        CREATE UNIQUE INDEX uq_marketplace_subscription_tenant
            ON marketplace_subscriptions (tenant_id) WHERE tenant_id IS NOT NULL;

        CREATE TABLE marketplace_operations (
            id varchar(255) PRIMARY KEY,
            tenant_id uuid REFERENCES tenants(id) ON DELETE SET NULL,
            marketplace varchar(16) NOT NULL,
            subscription_external_id varchar(255) NOT NULL,
            action varchar(32) NOT NULL,
            outcome varchar(64) NOT NULL,
            received_at timestamptz NOT NULL DEFAULT now()
        );
        CREATE INDEX ix_marketplace_operations_tenant_id ON marketplace_operations (tenant_id);
    """)
    for table in tenant_tables(op.get_bind()):
        if table.name in _TABLES:
            for statement in install_statements(table):
                op.execute(statement)


def downgrade() -> None:
    op.execute("DROP TABLE marketplace_operations")
    op.execute("DROP TABLE marketplace_subscriptions")
    execute_with_lock_retries(
        op,
        ["ALTER TABLE tenants DROP CONSTRAINT ck_tenant_marketplace, DROP COLUMN marketplace"],
    )
