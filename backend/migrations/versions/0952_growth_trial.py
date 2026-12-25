"""Cardless 14-day Growth trials, and the plan a signup chose on the pricing page.

``growth_trials`` keeps one row per trial ever started. Its unique tenant
and email keep a trial to one per organization and one per email, and the
row outlives the organization (the tenant link becomes NULL on deletion).

``self_serve_signups.billing_interval`` is made sure of: a signup from the
pricing page carries the plan (``free``, ``starter`` or ``growth``, which
``ck_self_serve_signups_plan`` already allows) and, for a paid plan, whether
it is billed monthly or yearly, so signup can open that plan's Checkout. An
earlier draft of ``0951_free_signup`` dropped the column, so it is added
back where it is missing.

Revision ID: 0952_growth_trial
Revises: 0951_free_signup
"""

from alembic import op

from backend.migrations.lock_retry import execute_with_lock_retries

revision = "0952_growth_trial"
down_revision = "0951_free_signup"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(
        """CREATE TABLE IF NOT EXISTS growth_trials (
            id uuid PRIMARY KEY,
            tenant_id uuid REFERENCES tenants (id) ON DELETE SET NULL,
            email varchar(320) NOT NULL,
            started_at timestamptz NOT NULL,
            ends_at timestamptz NOT NULL,
            ended_at timestamptz,
            outcome varchar(24),
            CONSTRAINT ck_growth_trials_outcome CHECK (
                outcome IS NULL
                OR outcome IN ('upgraded', 'moved_to_free', 'organization_deleted')
            ),
            CONSTRAINT ck_growth_trials_ended_outcome CHECK ((ended_at IS NULL) = (outcome IS NULL))
        )"""
    )
    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_growth_trials_tenant ON growth_trials (tenant_id)"
    )
    op.execute("CREATE UNIQUE INDEX IF NOT EXISTS uq_growth_trials_email ON growth_trials (email)")
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_growth_trials_running ON growth_trials (ends_at) "
        "WHERE ended_at IS NULL"
    )
    execute_with_lock_retries(
        op,
        [
            "ALTER TABLE self_serve_signups "
            "ADD COLUMN IF NOT EXISTS billing_interval varchar(8), "
            "DROP CONSTRAINT IF EXISTS ck_self_serve_signups_billing_interval, "
            "ADD CONSTRAINT ck_self_serve_signups_billing_interval "
            "CHECK (billing_interval IS NULL OR billing_interval IN ('month', 'year'))",
        ],
    )


def downgrade() -> None:
    # ``billing_interval`` stays: ``0951_free_signup`` keeps it as well.
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("DROP TABLE IF EXISTS growth_trials")
