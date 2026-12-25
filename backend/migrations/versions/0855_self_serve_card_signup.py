"""Self-serve signup starts a plan trial in Stripe Checkout before provisioning.

A verified signup moves to ``card_pending`` and gets a Stripe customer. Its
chosen plan and billing interval pick the Checkout subscription price. The
``checkout.session.completed`` webhook provisions the organization and
records the Checkout session that did it (unique, so a replay can never
provision a second tenant), the card fingerprint and whether that card got
the trial (one trial per card).

``open_checkout_session_id`` is the latest Checkout session Lodge created
for the signup; restarting the card step expires it, so only one can
complete. ``return_secret_hash`` binds the Checkout return page to the
browser that verified the email. ``setup_link_ciphertext`` holds the
encrypted password-setup link the return page shows and the welcome email
sends.

Revision ID: 0855_self_serve_card_signup
Revises: 0854_posthog_analytics
"""

from alembic import op

from backend.migrations.lock_retry import execute_with_lock_retries

revision = "0855_self_serve_card_signup"
down_revision = "0854_posthog_analytics"
branch_labels = None
depends_on = None

_COLUMNS = """
ALTER TABLE self_serve_signups
    ADD COLUMN plan varchar(16),
    ADD COLUMN billing_interval varchar(8),
    ADD COLUMN starting_use_case varchar(64),
    ADD COLUMN starting_use_case_status varchar(16),
    ADD COLUMN starting_use_case_error text,
    ADD COLUMN stripe_customer_id varchar(255),
    ADD COLUMN open_checkout_session_id varchar(255),
    ADD COLUMN checkout_session_id varchar(255),
    ADD COLUMN card_fingerprint varchar(64),
    ADD COLUMN trial_granted boolean,
    ADD COLUMN return_secret_hash varchar(64),
    ADD COLUMN setup_link_ciphertext text,
    ADD COLUMN setup_email_sent_at timestamptz,
    ADD CONSTRAINT ck_self_serve_signups_plan
        CHECK (plan IS NULL OR plan IN ('starter', 'growth')),
    ADD CONSTRAINT ck_self_serve_signups_billing_interval
        CHECK (billing_interval IS NULL OR billing_interval IN ('month', 'year'))
"""


def upgrade() -> None:
    execute_with_lock_retries(
        op,
        [
            _COLUMNS,
            "CREATE UNIQUE INDEX uq_self_serve_signups_checkout_session "
            "ON self_serve_signups (checkout_session_id) WHERE checkout_session_id IS NOT NULL",
            "CREATE INDEX ix_self_serve_signups_use_case_pending "
            "ON self_serve_signups (updated_at) WHERE starting_use_case_status = 'pending'",
            "CREATE INDEX ix_self_serve_signups_card_fingerprint "
            "ON self_serve_signups (card_fingerprint) WHERE card_fingerprint IS NOT NULL",
            "CREATE INDEX ix_self_serve_signups_welcome_unsent "
            "ON self_serve_signups (updated_at) "
            "WHERE setup_link_ciphertext IS NOT NULL AND setup_email_sent_at IS NULL",
        ],
    )


def downgrade() -> None:
    execute_with_lock_retries(
        op,
        [
            "DROP INDEX ix_self_serve_signups_welcome_unsent",
            "DROP INDEX ix_self_serve_signups_card_fingerprint",
            "DROP INDEX ix_self_serve_signups_use_case_pending",
            "DROP INDEX uq_self_serve_signups_checkout_session",
            "ALTER TABLE self_serve_signups "
            "DROP CONSTRAINT ck_self_serve_signups_billing_interval, "
            "DROP CONSTRAINT ck_self_serve_signups_plan, "
            "DROP COLUMN plan, DROP COLUMN billing_interval, "
            "DROP COLUMN starting_use_case, "
            "DROP COLUMN starting_use_case_status, DROP COLUMN starting_use_case_error, "
            "DROP COLUMN stripe_customer_id, DROP COLUMN open_checkout_session_id, "
            "DROP COLUMN checkout_session_id, "
            "DROP COLUMN card_fingerprint, DROP COLUMN trial_granted, "
            "DROP COLUMN return_secret_hash, DROP COLUMN setup_link_ciphertext, "
            "DROP COLUMN setup_email_sent_at",
        ],
    )
