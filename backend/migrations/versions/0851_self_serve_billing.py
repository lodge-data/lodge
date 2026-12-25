"""Stripe billing for self-serve tenants.

Tenants gain their plan (``starter``, ``growth``, ``enterprise``; every
existing tenant is ``enterprise``), the Stripe customer and the platform-fee
subscription with its interval, trial end, paid period end and cancellation,
the card fingerprint, the billing state (trialing, active, past due,
restricted, canceled), the monthly spend cap, and the month-to-date rated
amount the spend-cap gate reads. Invoices gain the Stripe invoice that charged them
and its payment status. ``stripe_events`` records every verified webhook
event once, so a replay never applies twice.

Revision ID: 0851_self_serve_billing
Revises: 0850_geo_raster_overlays
"""

from alembic import op

from backend.core.db.tenant_policies import install_statements, tenant_tables
from backend.migrations.lock_retry import execute_with_lock_retries

revision = "0851_self_serve_billing"
down_revision = "0850_geo_raster_overlays"
branch_labels = None
depends_on = None

_TENANT_COLUMNS = """
ALTER TABLE tenants
    ADD COLUMN plan varchar(16) NOT NULL DEFAULT 'enterprise',
    ADD COLUMN stripe_customer_id varchar(255),
    ADD COLUMN stripe_subscription_id varchar(255),
    ADD COLUMN billing_interval varchar(8),
    ADD COLUMN trial_ends_at timestamptz,
    ADD COLUMN current_period_end timestamptz,
    ADD COLUMN cancel_at_period_end boolean NOT NULL DEFAULT false,
    ADD COLUMN canceled_at timestamptz,
    ADD COLUMN card_fingerprint varchar(64),
    ADD COLUMN billing_state varchar(16) NOT NULL DEFAULT 'active',
    ADD COLUMN billing_state_changed_at timestamptz,
    ADD COLUMN spend_cap_usd numeric(12, 2),
    ADD COLUMN month_to_date_microusd bigint,
    ADD COLUMN month_to_date_at timestamptz,
    ADD CONSTRAINT ck_tenant_billing_state
        CHECK (billing_state IN ('trialing', 'active', 'past_due', 'restricted', 'canceled')),
    ADD CONSTRAINT ck_tenant_plan CHECK (plan IN ('starter', 'growth', 'enterprise')),
    ADD CONSTRAINT ck_tenant_billing_interval
        CHECK (billing_interval IS NULL OR billing_interval IN ('month', 'year')),
    ADD CONSTRAINT ck_tenant_spend_cap CHECK (spend_cap_usd IS NULL OR spend_cap_usd >= 0)
"""

_INVOICE_COLUMNS = """
ALTER TABLE tenant_invoices
    ADD COLUMN stripe_invoice_id varchar(255),
    ADD COLUMN payment_status varchar(16) NOT NULL DEFAULT 'none',
    ADD COLUMN hosted_invoice_url text,
    ADD COLUMN paid_at timestamptz,
    ADD CONSTRAINT ck_tenant_invoice_payment_status
        CHECK (payment_status IN ('none', 'deferred', 'open', 'paid', 'failed', 'void'))
"""


def upgrade() -> None:
    execute_with_lock_retries(
        op,
        [
            _TENANT_COLUMNS,
            "CREATE UNIQUE INDEX uq_tenants_stripe_customer ON tenants (stripe_customer_id) "
            "WHERE stripe_customer_id IS NOT NULL",
            "CREATE UNIQUE INDEX uq_tenants_stripe_subscription ON tenants "
            "(stripe_subscription_id) WHERE stripe_subscription_id IS NOT NULL",
            _INVOICE_COLUMNS,
            "CREATE INDEX ix_tenant_invoices_stripe_invoice ON tenant_invoices "
            "(stripe_invoice_id) WHERE stripe_invoice_id IS NOT NULL",
        ],
    )
    op.execute("""
        CREATE TABLE stripe_events (
            id varchar(255) PRIMARY KEY,
            tenant_id uuid REFERENCES tenants(id) ON DELETE SET NULL,
            type varchar(128) NOT NULL,
            outcome varchar(64) NOT NULL,
            received_at timestamptz NOT NULL DEFAULT now()
        );
        CREATE INDEX ix_stripe_events_tenant_id ON stripe_events (tenant_id);
    """)
    table = next(table for table in tenant_tables(op.get_bind()) if table.name == "stripe_events")
    for statement in install_statements(table):
        op.execute(statement)


def downgrade() -> None:
    op.execute("DROP TABLE stripe_events")
    execute_with_lock_retries(
        op,
        [
            "DROP INDEX ix_tenant_invoices_stripe_invoice",
            "ALTER TABLE tenant_invoices DROP CONSTRAINT ck_tenant_invoice_payment_status, "
            "DROP COLUMN stripe_invoice_id, DROP COLUMN payment_status, "
            "DROP COLUMN hosted_invoice_url, DROP COLUMN paid_at",
            "DROP INDEX uq_tenants_stripe_subscription",
            "DROP INDEX uq_tenants_stripe_customer",
            "ALTER TABLE tenants DROP CONSTRAINT ck_tenant_billing_state, "
            "DROP CONSTRAINT ck_tenant_plan, DROP CONSTRAINT ck_tenant_billing_interval, "
            "DROP CONSTRAINT ck_tenant_spend_cap, DROP COLUMN plan, "
            "DROP COLUMN stripe_customer_id, DROP COLUMN stripe_subscription_id, "
            "DROP COLUMN billing_interval, DROP COLUMN trial_ends_at, "
            "DROP COLUMN current_period_end, DROP COLUMN cancel_at_period_end, "
            "DROP COLUMN canceled_at, "
            "DROP COLUMN card_fingerprint, DROP COLUMN billing_state, "
            "DROP COLUMN billing_state_changed_at, DROP COLUMN spend_cap_usd, "
            "DROP COLUMN month_to_date_microusd, DROP COLUMN month_to_date_at",
        ],
    )
